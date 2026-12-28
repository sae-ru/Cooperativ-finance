"""One-step predictive scenarios and selection on previously settled economic results."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cooperative_clearing.modules.risk.domain.capacity_stability import (
    CapacityResult,
    LineEstimate,
    StabilityPolicy,
    SwitchReason,
    SwitchReview,
    line_evidence,
)

Method = Literal["WINDOW", "REVISED", "LAST"]
METHODS: tuple[Method, ...] = ("WINDOW", "REVISED", "LAST")


class SelectionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    stability: StabilityPolicy | None = Field(None, exclude_if=lambda v: v is None)
    lookback: int = Field(8, ge=1, le=24)
    min_history: int = Field(3, ge=1, le=24)
    coverage_bps: int = Field(8000, ge=1, le=10000)
    service_bps: int = Field(5000, ge=0, le=10000)
    switch_bps: int = Field(100, ge=0, le=10000)

    @model_validator(mode="after")
    def check_history(self) -> Self:
        if self.min_history > self.lookback:
            raise ValueError("Minimum history cannot exceed the selection window")
        if self.stability and self.stability.min_wins > self.lookback:
            raise ValueError("Required wins exceed the selection window")
        return self


@dataclass(frozen=True)
class SpareCapacity:
    slots: int
    value: Decimal


@dataclass(frozen=True)
class LineReservation:
    predicted: int
    reserved: int
    lower: int
    upper: int
    samples: int
    weights: list[int]
    expected_cost: Decimal
    blocked_value: Decimal
    estimate: Annotated[LineEstimate | None, Field(exclude_if=lambda v: v is None)] = None


def reserve_line(
    policy: SelectionPolicy,
    *,
    predicted: int,
    errors: list[int],
    capacity: int,
    price: int,
    booking_bps: int,
    rush_bps: int,
    spare: SpareCapacity,
    max_extra: int,
    month: int,
    start: int,
    history: list[CapacityResult] | None = None,
    flexible: list[int] | None = None,
    margin: int = 0,
) -> LineReservation:
    """Use paired past demand errors and flexibility. Compare unrounded losses."""
    stable = policy.stability
    if month < start and not stable:
        return LineReservation(0, 0, 0, 0, 0, [1] + [0] * capacity, Decimal(0), Decimal(0))

    recent = errors[-policy.lookback :]
    scenarios = [predicted, *(min(capacity, max(0, predicted + e)) for e in recent)]
    if len(recent) < policy.min_history:
        # No evidence of stability yet. Include each feasible volume once.
        scenarios.extend(range(capacity + 1))
    normal = stable.rush_limit if stable else capacity
    limits = [normal] * len(scenarios)
    if flexible is not None and recent:
        limits[1 : 1 + len(recent)] = flexible[-len(recent) :]
    if month < start:
        scenarios, limits = [0], [normal]
    paired = list(zip(scenarios, limits, strict=True))
    scenarios.sort()
    n = len(scenarios)
    tail = n * (10000 - policy.coverage_bps) // 20000
    weights = [scenarios.count(q) for q in range(capacity + 1)]

    def charge(r: int) -> Decimal:
        rate = n * booking_bps * r + rush_bps * sum(min(h, max(0, q - r)) for q, h in paired)
        return Decimal(price * rate).scaleb(-4)

    def missed(r: int) -> int:
        return sum(max(0, q - r - h) for q, h in paired)

    def blocked(r: int) -> int:
        return sum(
            min(max_extra, capacity - q) - min(max_extra, max(0, min(capacity, r + h) - max(q, r)))
            for q, h in paired
        )

    # Scale by both positive denominators so a rounded estimate cannot flip a tie.
    slots, value = max(1, spare.slots), spare.value
    if stable and history is not None:
        slots, value = line_evidence(history, spare.slots, spare.value, stable.prior_slots)

    def loss(r: int) -> Decimal:
        return (charge(r) + margin * missed(r)) * slots + value * blocked(r)

    floor = (n * policy.service_bps + 9999) // 10000
    minimum = scenarios[floor - 1] if floor else 0
    if month == start:
        minimum = capacity
    # In a tie leave more room for substitutions. A new arrival is protected even above R.
    reserved = min(range(minimum, capacity + 1), key=loss) if month >= start else 0
    precision = Decimal("0.000001")
    estimate = None
    if stable and history is not None:
        estimate = LineEstimate(
            sum(row.quota for row in history),
            sum(row.used for row in history),
            sum((row.earned for row in history), Decimal(0)),
            (value / slots).quantize(precision),
            n,
            sum(q > reserved + h for q, h in paired),
            (Decimal(margin * missed(reserved)) / n).quantize(precision),
        )
    return LineReservation(
        predicted,
        reserved,
        scenarios[tail],
        scenarios[-1 - tail],
        len(recent),
        weights,
        (charge(reserved) / n).quantize(precision),
        (value * blocked(reserved) / (slots * n)).quantize(precision),
        estimate,
    )


@dataclass(frozen=True)
class MethodScore:
    method: Method
    value: Decimal


@dataclass(frozen=True)
class ForecastChoice:
    method: Method
    switched: bool
    months: int
    scores: list[MethodScore]
    spare: SpareCapacity
    lines: list[LineReservation]
    review: Annotated[SwitchReview | None, Field(exclude_if=lambda v: v is None)] = None


def choose_method(
    policy: SelectionPolicy,
    previous: Method,
    closed: list[dict[Method, Decimal]],
    price: int,
    offers: dict[Method, list[LineReservation]],
    spare: SpareCapacity,
    held: int = 0,
) -> ForecastChoice:
    """Score complete parallel plans, keeping their wallets and queues out of the live path."""
    recent = closed[-policy.lookback :]
    scores = [MethodScore(m, sum((row[m] for row in recent), Decimal(0))) for m in METHODS]
    winner = max(scores, key=lambda s: s.value)
    incumbent = next(s for s in scores if s.method == previous)
    hurdle = Decimal(len(recent) * price * policy.switch_bps).scaleb(-4)
    if stability := policy.stability:
        window = scores[0]
        # Return to the reference immediately if it materially outperforms the
        # incumbent. A challenger must also survive losing its best observation.
        fallback = previous != "WINDOW" and window.value > incumbent.value + hurdle
        challenger = window if fallback else winner
        gains = [row[challenger.method] - row[previous] for row in recent]
        lead = challenger.value - incumbent.value
        wins = sum(g > 0 for g in gains)
        robust = lead - max(gains, default=Decimal(0))
        # Two correlated wins during the same brief shock are weak evidence.
        mid = len(gains) // 2
        early = sum(gains[:mid], Decimal(0))
        late = lead - early
        monthly = Decimal(price * policy.switch_bps).scaleb(-4)
        reason: SwitchReason
        if stability.window_only:
            reason = "FIXED"
        elif len(recent) < policy.min_history:
            reason = "HISTORY"
        elif fallback:
            reason = "FALLBACK"
        elif lead <= 0:
            reason = "LEADER"
        elif lead <= hurdle:
            reason = "THRESHOLD"
        elif held < stability.hold_months:
            reason = "HOLD"
        elif (
            wins < stability.min_wins
            or robust <= hurdle
            or early <= mid * monthly
            or late <= (len(gains) - mid) * monthly
        ):
            reason = "FRAGILE"
        else:
            reason = "SWITCH"
        review = SwitchReview(reason, held, wins, lead, robust, early, late, hurdle)
        chosen = challenger.method if reason in ("SWITCH", "FALLBACK") else previous
        return ForecastChoice(
            chosen, chosen != previous, len(recent), scores, spare, offers[chosen], review
        )
    switch = len(recent) >= policy.min_history and winner.value > incumbent.value + hurdle
    method = winner.method if switch else previous
    return ForecastChoice(method, switch, len(recent), scores, spare, offers[method])
