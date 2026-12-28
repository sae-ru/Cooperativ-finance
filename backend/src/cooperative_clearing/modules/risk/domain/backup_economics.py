"""Pre-opening backup economics. Only closed observations enter the matching problem."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Bps = Annotated[int, Field(strict=True, ge=0, le=10000)]
Line = Annotated[int, Field(strict=True, ge=1, le=12)]
ZERO = Decimal(0)
PRECISION = Decimal("0.000001")


class SharedInfrastructure(BaseModel):
    """An independently identified common cause shared by arbitrary production lines."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    lines: tuple[Line, ...] = Field(min_length=2, max_length=12, strict=False)
    risk_bps: Bps = 8000

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.lines)) != len(self.lines):
            raise ValueError("A production line must occur only once per dependency")
        return self


class InfrastructureEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    group: Line
    start: int = Field(ge=1, le=120)
    months: int = Field(ge=1, le=120)
    remaining: int = Field(0, ge=0, le=3)


Payer = Literal["buyer", "maker"]


class Pledge(BaseModel):
    """An explicit grant from one named account. Limits are in monetary units."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    role: Payer
    line: Line
    monthly: int = Field(ge=1, le=10000)
    limit: int = Field(ge=1, le=1_000_000)
    start: int = Field(1, ge=1, le=120)
    through: int | None = Field(None, ge=1, le=120, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def valid_dates(self) -> Self:
        if self.through is not None and self.through < self.start:
            raise ValueError("The pledge must end on or after its start")
        return self


class LiquidityHold(BaseModel):
    """Part of discretionary funds unavailable at the booking cutoff."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    start: int = Field(ge=1, le=120)
    months: int = Field(ge=1, le=120)
    blocked_bps: Bps = 10000


class BookingReserve(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    target: int = Field(12, ge=1, le=10000)
    floor: int = Field(0, ge=0, le=10000)
    payout_bps: Bps = 5000
    donor_bps: Bps = 1000
    max_share_bps: Bps = 2500
    max_streak: int = Field(2, ge=1, le=120)
    min_lines: Line = 3
    horizon: int = Field(12, ge=1, le=24)
    carry_bps: Bps = 8000
    contributors: tuple[Pledge, ...] | None = Field(
        None, strict=False, min_length=1, max_length=24, exclude_if=lambda v: v is None
    )
    holds: tuple[LiquidityHold, ...] | None = Field(
        None, strict=False, min_length=1, max_length=12, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def check_floor(self) -> Self:
        if self.floor > self.target:
            raise ValueError("Booking reserve floor exceeds target")
        return self

    def blocked(self, month: int) -> int:
        return max((h.blocked_bps for h in self.holds or ()
                    if h.start <= month < h.start + h.months), default=0)


class BookingFunding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    pool: BookingReserve | None = Field(None, exclude_if=lambda v: v is None)
    lookback: int = Field(12, ge=1, le=120)
    prior_bps: Bps = 2500
    prior_lots: int = Field(2, ge=1, le=120)
    pledges: tuple[Pledge, ...] | None = Field(
        None, strict=False, min_length=1, max_length=24, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def unique_donors(self) -> Self:
        contributors = self.pool.contributors if self.pool else None
        donors = [(p.role, p.line) for p in (self.pledges or ()) + (contributors or ())]
        if len(set(donors)) != len(donors):
            raise ValueError("One pledge per participant account")
        return self


class BackupPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    funding: BookingFunding | None = Field(None, exclude_if=lambda v: v is None)
    signal_bps: Bps = 8000
    memory_bps: Bps = 3000
    reactive_bps: Bps = 5000
    minimum_bps: Bps = 50
    buyer_bps: Bps = 5000
    refund_every: int = Field(3, ge=0, le=120)
    advance_units: int = Field(1, ge=1, le=10000)
    standby_bps: tuple[Bps, ...] | None = Field(
        None, min_length=12, max_length=12, strict=False, exclude_if=lambda v: v is None
    )
    groups: tuple[SharedInfrastructure, ...] | None = Field(
        None, min_length=1, max_length=12, strict=False, exclude_if=lambda v: v is None
    )
    warnings: tuple[InfrastructureEvent, ...] | None = Field(
        None, min_length=1, max_length=12, strict=False, exclude_if=lambda v: v is None
    )
    incidents: tuple[InfrastructureEvent, ...] | None = Field(
        None, min_length=1, max_length=12, strict=False, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def known_groups(self) -> Self:
        for event in (self.warnings or ()) + (self.incidents or ()):
            if event.group > len(self.groups or ()):
                raise ValueError("Unknown infrastructure group")
        return self

    def outages(self, month: int, warning: bool = False) -> dict[int, int]:
        result: dict[int, int] = {}
        for event in (self.warnings if warning else self.incidents) or ():
            if event.start <= month < event.start + event.months:
                result[event.group] = min(result.get(event.group, 3), event.remaining)
        return result

    def tariffs(self, price: int, default: Decimal) -> list[Decimal]:
        if self.standby_bps is None:
            return [default] * 12
        return [Decimal(price * b).scaleb(-4) for b in self.standby_bps]

    def buyer_limit(self, price: int, default: Decimal) -> int:
        # Up to three primary slots and three additional bookings per buyer.
        ceiling = 3 * (default + max(self.tariffs(price, default))) * self.buyer_bps
        return int(ceiling.scaleb(-4).to_integral_value(rounding="ROUND_CEILING"))


@dataclass(frozen=True)
class Observation:
    denied: int
    unmet: int
    spare: int
    quota: int
    earned: Decimal
    orders: int = 0
    requested: int = 0
    granted: int = 0
    own: int = 0


@dataclass(frozen=True)
class Quote:
    buyer: int
    maker: int
    lot: int
    slot: int
    groups: list[int]
    signal: Decimal
    unmet: Decimal
    ready: Decimal
    survival: Decimal
    opportunity: Decimal
    fee: Decimal
    net: Decimal
    raw_net: Annotated[Decimal | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class BackupDecision:
    samples: int
    candidates: int
    shared: int
    rejected: int
    selected: list[Quote]
    best_rejected: Annotated[Quote | None, Field(exclude_if=lambda v: v is None)] = None


def _match(weights: list[list[int]]) -> list[tuple[int, int]]:
    """Maximum weight bipartite assignment with one free skip column per claim."""
    if not weights or not weights[0]:
        return []
    n, slots = len(weights), len(weights[0])
    m = slots + n
    # Rectangular Hungarian algorithm. Column zero roots each augmenting path.
    row_cost, col_cost = [0] * (n + 1), [0] * (m + 1)
    owner, parent = [0] * (m + 1), [0] * (m + 1)
    infinity = (max(map(max, weights)) + 1) * (m + 1)
    for i in range(1, n + 1):
        owner[0] = i
        best, used = [infinity] * (m + 1), [False] * (m + 1)
        j = 0
        while owner[j]:
            used[j] = True
            r = owner[j]
            delta, nxt = infinity, 0
            for k in range(1, m + 1):
                if used[k]:
                    continue
                weight = weights[r - 1][k - 1] if k <= slots else 0
                cost = -weight - row_cost[r] - col_cost[k]
                if cost < best[k]:
                    best[k], parent[k] = cost, j
                if best[k] < delta:
                    delta, nxt = best[k], k
            for k in range(m + 1):
                if used[k]:
                    row_cost[owner[k]] += delta
                    col_cost[k] -= delta
                else:
                    best[k] -= delta
            j = nxt
        while j:
            owner[j] = owner[parent[j]]
            j = parent[j]
    return sorted(
        (r - 1, k) for k, r in enumerate(owner[1 : slots + 1]) if r and weights[r - 1][k]
    )


def choose_backups(
    policy: BackupPolicy,
    *,
    claims: list[tuple[bool, int, int]],
    slots: list[tuple[int, int]],
    warning: list[int],
    neighbors: int,
    prices: list[Decimal],
    margin: int,
    price: int,
    history: list[list[Observation]],
    factor: Decimal | None = None,
    blind: bool = False,
    fixed: list[tuple[int, int]] | None = None,
) -> BackupDecision:
    """Maximize additional value relative to reactive substitution, preserving urgency."""
    threshold = Decimal(price * policy.minimum_bps).scaleb(-4)
    observations = [[month[i] for month in history] for i in range(12)]
    quotes = {}
    rejected = []
    shared = 0
    for r, (_, lot, buyer) in enumerate(claims):
        signal = Decimal(
            policy.signal_bps if lot >= warning[buyer] else policy.memory_bps
        ).scaleb(-4)
        prior = Decimal(10000 - policy.reactive_bps).scaleb(-4)
        recent = observations[buyer]
        unmet = (2 * prior + sum(h.unmet for h in recent)) / (2 + sum(h.denied for h in recent))
        for k, (maker, slot) in enumerate(slots):
            if not 1 <= (maker - buyer) % 12 <= neighbors:
                continue
            groups = []
            survival = Decimal(1)
            for num, group in enumerate(policy.groups or (), 1):
                if buyer + 1 in group.lines and maker + 1 in group.lines:
                    groups.append(num)
                    if not blind:
                        survival *= Decimal(10000 - group.risk_bps).scaleb(-4)
            shared += int(bool(groups))
            past = observations[maker]
            ready = Decimal(1 + sum(h.spare > slot for h in past)) / (1 + len(past))
            earned = sum((h.earned for h in past), ZERO)
            opportunity = max(ZERO, earned) / max(1, sum(h.quota for h in past))
            benefit = signal * unmet * ready * survival * (margin - opportunity)
            quote = Quote(
                buyer + 1, maker + 1, lot + 1, slot + 1, groups, signal,
                unmet.quantize(PRECISION), ready.quantize(PRECISION), survival.quantize(PRECISION),
                opportunity.quantize(PRECISION), prices[maker],
                (benefit * (1 if factor is None else factor) - prices[maker]).quantize(PRECISION),
                (benefit - prices[maker]).quantize(PRECISION) if factor is not None else None,
            )
            if fixed is not None or quote.net > threshold:
                quotes[r, k] = quote
            else:
                rejected.append(quote)
    if fixed is not None:
        return BackupDecision(len(history), len(quotes), shared, 0, [quotes[p] for p in fixed])
    weights = [[0] * len(slots) for _ in claims]
    # One profitable protected lot takes precedence over any aggregate value tie.
    bonus = 1 + sum(int(q.net.scaleb(6)) for q in quotes.values())
    for (r, k), q in quotes.items():
        weights[r][k] = int(q.net.scaleb(6)) + (0 if claims[r][0] else bonus)
    return BackupDecision(
        len(history), len(quotes) + len(rejected), shared, len(rejected),
        [quotes[pair] for pair in _match(weights)],
        max(rejected, key=lambda q: q.net, default=None),
    )
