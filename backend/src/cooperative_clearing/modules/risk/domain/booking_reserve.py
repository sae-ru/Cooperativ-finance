"""A ring-fenced, contributor-funded booking balance and ex ante cancellation estimates."""

from dataclasses import dataclass, replace
from decimal import ROUND_FLOOR, Decimal
from typing import Literal

from cooperative_clearing.modules.risk.domain.backup_economics import (
    PRECISION,
    ZERO,
    BookingReserve,
    Observation,
    Payer,
)

Party = tuple[Payer, int]
Ranking = Literal["HORIZON", "NOW", "ROTATE"]


@dataclass(frozen=True)
class Contributor:
    role: Payer
    line: int
    free: Decimal
    allowed: int
    resting: bool
    deposit: int
    cumulative: int
    remaining: int
    streak: int


@dataclass(frozen=True)
class Cancellation:
    buyer: int
    maker: int
    lot: int
    standby: bool
    protected: bool
    shortfall: Decimal
    demand: Decimal
    rush_chance: Decimal
    immediate: Decimal
    persistence: Decimal
    follow_up: Decimal
    projected: Decimal
    buyer_paid: Decimal = ZERO
    maker_paid: Decimal = ZERO

    @property
    def paid(self) -> Decimal:
        return self.buyer_paid + self.maker_paid

    def effect(self, months: int) -> Decimal:
        """Net loss from cancelling the seat, including the saved fee."""
        if months < 1:
            return ZERO
        value = self.immediate
        flow = self.follow_up
        for _ in range(1, months):
            value += flow
            flow *= self.persistence
        return value.quantize(PRECISION)


@dataclass(frozen=True)
class ReserveMonth:
    opening: Decimal
    blocked_bps: int
    affected: int
    common: bool
    budget: Decimal
    deposited: int
    spent: Decimal
    closing: Decimal
    donors: list[Contributor]
    claims: list[Cancellation]


@dataclass(frozen=True)
class ReserveAudit:
    deposited: int
    spent: Decimal
    closing: Decimal
    peak: Decimal
    shortage_months: int
    exhausted_months: int
    rests: int
    largest_donor: int
    rescued: int
    cancelled: int
    avoided: Decimal
    exposure: Decimal


def summarize(months: list[ReserveMonth]) -> ReserveAudit:
    claims = [q for m in months for q in m.claims]
    return ReserveAudit(
        sum(m.deposited for m in months),
        sum((m.spent for m in months), ZERO),
        months[-1].closing,
        max(m.closing for m in months),
        sum(m.common for m in months),
        sum(m.common and m.opening == m.spent for m in months),
        sum(d.resting for m in months for d in m.donors),
        max((d.cumulative for d in months[-1].donors), default=0),
        sum(bool(q.paid) for q in claims),
        sum(not q.paid for q in claims),
        sum((q.projected for q in claims if q.paid), ZERO),
        sum((q.projected for q in claims if not q.paid), ZERO),
    )


@dataclass(frozen=True)
class Outlook:
    """Only known demand forecasts and closed dates enter this estimate."""

    predicted: list[int]
    history: list[list[Observation]]
    margin: int
    freight: int
    rush: Decimal
    rush_slots: list[int]

    def estimate(
        self, policy: BookingReserve, buyer: int, maker: int, lot: int,
        protected: bool, fee: Decimal, gap: Decimal, backup_net: Decimal | None, reserved: int,
    ) -> Cancellation:
        past = [row[buyer] for row in self.history]
        n = len(past)
        demand = Decimal(int(self.predicted[buyer] >= lot) + sum(
            h.orders >= lot for h in past
        )) / (1 + n)
        rush = ZERO
        if backup_net is None and lot - reserved <= self.rush_slots[buyer]:
            # A technically possible slot starts with two successes, updated at each close.
            rush = Decimal(2 + sum(h.granted for h in past)) / (
                2 + sum(h.requested for h in past)
            )
        unmet = Decimal(1 + sum(h.unmet for h in past)) / (2 + sum(h.denied for h in past))
        # Missed current margin and the expense of a rush or substitute are alternatives.
        if backup_net is None:
            lost = demand * (1 - rush) * unmet * self.margin
            immediate = lost + demand * (
                rush * self.rush + (1 - rush) * (1 - unmet) * self.freight
            ) - fee
        else:
            immediate = backup_net
            lost = min(Decimal(self.margin), max(ZERO, backup_net + fee))
        # A missing margin can propagate only while own work remains constrained.
        stressed = sum(h.own < h.orders for h in past)
        persistence = (Decimal(policy.carry_bps).scaleb(-4) * (1 + stressed) / (2 + n))
        claim = Cancellation(
            buyer + 1, maker + 1, lot, backup_net is not None, protected, gap,
            demand.quantize(PRECISION), rush.quantize(PRECISION),
            immediate.quantize(PRECISION), persistence.quantize(PRECISION),
            (lost * persistence).quantize(PRECISION), ZERO,
        )
        return replace(claim, projected=claim.effect(policy.horizon))


def fair_batch(
    capacity: list[int], needed: int, share_bps: int, previous: list[int], offset: int,
) -> list[int]:
    """Largest feasible integer batch. No donor exceeds a share of actual collections."""
    result = [0] * len(capacity)
    total = min(needed, sum(capacity))
    if not total or sum(x > 0 for x in capacity) * share_bps < 10000:
        return result
    while total:
        limit = total * share_bps // 10000
        available = sum(min(x, limit) for x in capacity)
        if available >= total:
            break
        # No size between available and total can work at a lower individual cap.
        total = available
    if not total:
        return result
    # Water filling by cumulative gifts. Resolve indivisible ties in rotating order.
    cap = [min(x, limit) for x in capacity]
    low, high = 0, max(previous) + limit
    while low < high:
        level = (low + high + 1) // 2
        if sum(min(c, max(0, level - p)) for c, p in zip(cap, previous, strict=True)) <= total:
            low = level
        else:
            high = level - 1
    result = [min(c, max(0, low - p)) for c, p in zip(cap, previous, strict=True)]
    left = total - sum(result)
    for k in range(len(cap)):
        i = (k + offset) % len(cap)
        if left and result[i] < cap[i] and result[i] + previous[i] == low:
            result[i] += 1
            left -= 1
    if left:
        raise AssertionError("unallocated booking reserve deposit")
    return result


class ReserveLedger:
    def __init__(
        self, policy: BookingReserve, ranking: Ranking = "HORIZON", skip_month: int | None = None
    ) -> None:
        self.policy = policy
        self.ranking = ranking
        self.skip_month = skip_month
        self.balance = ZERO
        self.donors = policy.contributors or ()
        self.paid = [0] * len(self.donors)
        self.streak = [0] * len(self.donors)

    def budget(self, month: int, affected: int) -> Decimal:
        p = self.policy
        if month == self.skip_month or affected < p.min_lines:
            return ZERO
        return min(max(ZERO, self.balance - p.floor), Decimal(p.target * p.payout_bps).scaleb(-4))

    def priority(self, claim: Cancellation, month: int) -> tuple[bool, bool, int, Decimal, int]:
        value = claim.immediate if self.ranking == "NOW" else claim.projected
        score = value / claim.shortfall if self.ranking != "ROTATE" else ZERO
        return (
            not claim.protected, claim.standby, claim.lot, -score, (claim.buyer - month) % 12
        )

    def close(
        self, month: int, affected: int, budget: Decimal, claims: list[Cancellation],
        surplus: dict[Party, Decimal],
    ) -> ReserveMonth:
        policy = self.policy
        spent = sum((q.paid for q in claims), ZERO)
        opening = self.balance
        # Deposits enter the fund only after this opening's decisions have been settled.
        needed = int((policy.target - opening + spent).to_integral_value(rounding=ROUND_FLOOR))
        offers = []
        for i, p in enumerate(self.donors):
            free = max(ZERO, surplus[p.role, p.line - 1])
            resting = self.streak[i] >= policy.max_streak
            active = p.start <= month <= (p.through or 120)
            allowed = min(
                p.monthly, p.limit - self.paid[i], int(free * policy.donor_bps / 10000)
            ) if active and not resting else 0
            offers.append((free, resting and active, allowed))
        deposits = fair_batch(
            [x[2] for x in offers], needed, policy.max_share_bps, self.paid, month - 1
        )
        donors = []
        for i, p in enumerate(self.donors):
            free, resting, allowed = offers[i]
            self.streak[i] = self.streak[i] + 1 if deposits[i] else 0
            self.paid[i] += deposits[i]
            donors.append(Contributor(
                p.role, p.line, free, allowed, resting, deposits[i], self.paid[i],
                p.limit - self.paid[i], self.streak[i],
            ))
        self.balance = opening - spent + sum(deposits)
        if not ZERO <= spent <= budget <= opening or not ZERO <= self.balance <= policy.target:
            raise AssertionError("unfunded reserve payment")
        return ReserveMonth(
            opening, policy.blocked(month), affected, affected >= policy.min_lines,
            budget, sum(deposits), spent,
            self.balance, donors, claims,
        )
