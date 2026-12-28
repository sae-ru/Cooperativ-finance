"""Issue one forecast per cutoff. Only closed arrival cohorts enter the window."""

from dataclasses import dataclass, fields
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from cooperative_clearing.modules.risk.domain.booking_accounts import EconomicAudit
from cooperative_clearing.modules.risk.domain.capacity_stability import CapacityResult
from cooperative_clearing.modules.risk.domain.forecast_selection import (
    ForecastChoice,
    Method,
    SelectionPolicy,
)
from cooperative_clearing.modules.risk.domain.production_incidents import Emergency


class DemandShock(BaseModel):
    """Replace actual arrivals on the first N lines, never the announced calendar."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    start: int = Field(ge=1, le=120)
    months: int = Field(ge=1, le=120)
    lots: int = Field(ge=0, le=3)
    lines: int = Field(12, ge=1, le=12)


class ForecastRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    selection: SelectionPolicy | None = Field(None, exclude_if=lambda v: v is None)
    trigger: int = Field(1, ge=1, le=3)
    confirm: int = Field(2, ge=0, le=6)
    bias: int = Field(0, ge=-3, le=3)
    booking_bps: int = Field(5, ge=0, le=10000)
    rush_bps: int = Field(100, ge=0, le=10000)


class ForecastPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    revision: ForecastRevision | None = Field(None, exclude_if=lambda v: v is None)
    window: int = Field(8, strict=True, ge=1, le=24)
    season: int = Field(4, strict=True, ge=0, le=12)
    horizon: int = Field(3, strict=True, ge=1, le=12)
    buffer_bps: int = Field(5000, strict=True, ge=0, le=10000)
    max_extra: int = Field(2, strict=True, ge=0, le=3)


class DemandForecaster:
    def __init__(self, policy: ForecastPolicy, starts: list[int], capacity: int) -> None:
        self.policy, self.starts, self.capacity = policy, starts, capacity
        self.history: list[list[int]] = []
        self.errors: list[list[int]] = []
        self.since = [s - 1 for s in starts]
        self.buffer_since = [0] * len(starts)
        self.streak = [0] * len(starts)

    def _estimate(self, i: int, month: int) -> int:
        if month < self.starts[i]:
            return 0
        p = self.policy
        start = max(self.since[i], len(self.history) - p.window)
        sample = range(start, len(self.history))
        if not sample:
            return self.capacity
        matching = [j for j in sample if p.season and (month - j - 1) % p.season == 0]
        observations = matching or list(sample)
        n = len(observations)
        mean = (sum(self.history[j][i] for j in observations) + n - 1) // n
        bias = p.revision.bias if p.revision else 0
        return min(self.capacity, max(0, mean + bias))

    def outlook(self) -> list[list[int]]:
        return [
            [self._estimate(i, len(self.history) + lead) for i in range(len(self.starts))]
            for lead in range(1, self.policy.horizon + 1)
        ]

    def reserve(self) -> list[int]:
        first = len(self.errors) - self.policy.window

        def buffer(i: int) -> int:
            recent = self.errors[max(first, self.buffer_since[i]) :]
            miss = max((max(0, row[i]) for row in recent), default=0)
            return (miss * self.policy.buffer_bps + 9999) // 10000

        return [
            min(self.capacity, self._estimate(i, len(self.history) + 1) + buffer(i))
            for i in range(len(self.starts))
        ]

    def record(self, arrivals: list[int]) -> list[bool]:
        if len(arrivals) != len(self.starts) or any(not 0 <= n <= self.capacity for n in arrivals):
            raise ValueError("invalid observed demand")
        month = len(self.history) + 1
        errors = [n - self._estimate(i, month) for i, n in enumerate(arrivals)]
        self.errors.append(errors)
        self.history.append(arrivals.copy())
        changed = [False] * len(arrivals)
        rule = self.policy.revision
        if rule and rule.confirm:
            for i, error in enumerate(errors):
                if month < self.starts[i] or abs(error) < rule.trigger:
                    self.streak[i] = 0
                    continue
                sign = 1 if error > 0 else -1
                self.streak[i] = sign * (1 + max(0, sign * self.streak[i]))
                if abs(self.streak[i]) >= rule.confirm:
                    # Retain the confirming observations, but not their stale risk buffer.
                    self.since[i] = month - rule.confirm
                    self.buffer_since[i] = month
                    changed[i] = True
                    self.streak[i] = 0
        return changed


def free_stock(closing: int, guaranteed: int, capacity: int) -> int:
    """Only use stock that the smallest next shipment can replace above the tank limit."""
    return max(0, min(closing, closing + guaranteed - capacity))


def free_wallet(
    closing: int,
    *,
    paid: int,
    closing_wage: int,
    months: int,
    price: int,
    capacity: int,
    income: int,
    floor: int,
) -> int:
    """Protect every remaining full-price purchase even under sustained income stress."""
    need = floor + months * max(0, capacity * price - income)
    return max(0, closing - paid - max(closing_wage, need))


@dataclass(frozen=True)
class CapacityUse:
    capacity: int
    predicted: int
    error: int
    shortfall: int
    reserved: int
    protected: int
    quota: int
    used: int
    received: int
    current: int


def total(rows: list[CapacityUse]) -> CapacityUse:
    return CapacityUse(
        **{f.name: sum(getattr(row, f.name) for row in rows) for f in fields(CapacityUse)}
    )


@dataclass(frozen=True)
class ReservationCost:
    over: int
    under: int
    idle: int
    blocked: int
    changes: int
    booking: Decimal
    unused: Decimal
    rush: Decimal
    total: Decimal


def reservation_cost(
    rule: ForecastRevision,
    use: CapacityUse,
    actual: int,
    changed: bool,
    price: int,
    limit: int,
    granted: int | None = None,
    standby: int = 0,
    exercised: int = 0,
    broken: int = 0,
    standby_cost: Decimal | None = None,
) -> ReservationCost:
    idle = max(broken, use.reserved - actual) + standby - exercised
    booking = Decimal(price * rule.booking_bps).scaleb(-4)
    extra = standby_cost if standby_cost is not None else standby * booking
    booked = use.reserved * booking + extra
    unused = max(broken, use.reserved - actual) * booking
    if standby:
        unused += extra * (standby - exercised) / standby
    rush = Decimal(price * rule.rush_bps * (use.shortfall if granted is None else granted)).scaleb(
        -4
    )
    return ReservationCost(
        over=max(0, use.predicted - actual),
        under=max(0, actual - use.predicted),
        idle=idle,
        blocked=min(limit, use.capacity - actual) - use.quota,
        changes=int(changed),
        booking=booked,
        unused=unused,
        rush=rush,
        total=booked + rush,
    )


def sum_costs(rows: list[ReservationCost]) -> ReservationCost:
    return ReservationCost(
        **{f.name: sum(getattr(row, f.name) for row in rows) for f in fields(ReservationCost)}
    )


@dataclass(frozen=True)
class ForecastMonth(CapacityUse):
    outlook: list[int]
    free_stock: int
    eligible: int
    affordable: int
    spent: int
    wages: int
    maker_surplus: int
    physical: Annotated[CapacityResult | None, Field(exclude_if=lambda v: v is None)] = None
    lines: Annotated[list[CapacityResult] | None, Field(exclude_if=lambda v: v is None)] = None
    costs: Annotated[ReservationCost | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class ForecastAudit(CapacityUse):
    buyers: list[CapacityUse]
    eligible: int
    affordable: int
    outlook: list[int]
    physical: Annotated[CapacityResult | None, Field(exclude_if=lambda v: v is None)] = None
    emergency: Annotated[Emergency | None, Field(exclude_if=lambda v: v is None)] = None
    economics: Annotated[EconomicAudit | None, Field(exclude_if=lambda v: v is None)] = None
    costs: Annotated[ReservationCost | None, Field(exclude_if=lambda v: v is None)] = None
    line_costs: Annotated[list[ReservationCost] | None, Field(exclude_if=lambda v: v is None)] = (
        None
    )


@dataclass(frozen=True)
class ForecastOutcome:
    error: int
    shortfall: int
    costs: ReservationCost
    produced: int
    current: int
    additional: int
    recovered: int
    waiting: int
    lost: int
    net_margin: Decimal
    value: Decimal
    physical: Annotated[CapacityResult | None, Field(exclude_if=lambda v: v is None)] = None
    emergency: Annotated[Emergency | None, Field(exclude_if=lambda v: v is None)] = None
    economics: Annotated[EconomicAudit | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class MethodOutcome:
    method: Method
    result: ForecastOutcome


@dataclass(frozen=True)
class StabilityAudit:
    unguarded: ForecastOutcome
    unguarded_switches: int
    pooled: ForecastOutcome
    unrestricted: ForecastOutcome
    prevented: int
    fallbacks: int


@dataclass(frozen=True)
class SelectionAudit:
    manual: ForecastOutcome
    methods: list[MethodOutcome]
    timeline: list[ForecastChoice]
    next_month: ForecastChoice
    switches: int
    evaluated: int
    covered: int
    width: int
    sufficient: int
    stability: Annotated[StabilityAudit | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class ContingencyAudit:
    reactive: ForecastOutcome
    zero_budget: ForecastOutcome
    external: ForecastOutcome
    intact: ForecastOutcome
    unfiltered: Annotated[ForecastOutcome | None, Field(exclude_if=lambda v: v is None)] = None
    blind: Annotated[ForecastOutcome | None, Field(exclude_if=lambda v: v is None)] = None
    retained: Annotated[ForecastOutcome | None, Field(exclude_if=lambda v: v is None)] = None
    producer_only: Annotated[ForecastOutcome | None, Field(exclude_if=lambda v: v is None)] = None
    uncalibrated: Annotated[ForecastOutcome | None, Field(exclude_if=lambda v: v is None)] = None
    prior_only: Annotated[ForecastOutcome | None, Field(exclude_if=lambda v: v is None)] = None
    self_funded: Annotated[ForecastOutcome | None, Field(exclude_if=lambda v: v is None)] = None
    invoiced: Annotated[ForecastOutcome | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class CancellationImpact:
    month: int
    months: int
    estimated: Decimal
    realized: Decimal
    output: int
    rush: Decimal


@dataclass(frozen=True)
class ReserveReview:
    no_pool: ForecastOutcome
    immediate: ForecastOutcome
    rotation: ForecastOutcome
    cancellation: list[CancellationImpact]


@dataclass(frozen=True)
class ForecastStress:
    static: ForecastOutcome
    issued: ForecastOutcome
    exact: ForecastOutcome
    selection: Annotated[SelectionAudit | None, Field(exclude_if=lambda v: v is None)] = None
    contingency: Annotated[ContingencyAudit | None, Field(exclude_if=lambda v: v is None)] = None
    pool: Annotated[ReserveReview | None, Field(exclude_if=lambda v: v is None)] = None
