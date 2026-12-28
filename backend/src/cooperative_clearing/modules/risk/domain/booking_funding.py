"""Prepaid seats, bounded gifts from named accounts and closed-month calibration."""

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Annotated

from pydantic import Field

from cooperative_clearing.modules.risk.domain.backup_economics import (
    PRECISION,
    ZERO,
    BackupDecision,
    BookingFunding,
    Payer,
)
from cooperative_clearing.modules.risk.domain.booking_reserve import (
    Cancellation,
    Outlook,
    Party,
    Ranking,
    ReserveAudit,
    ReserveLedger,
    ReserveMonth,
)
from cooperative_clearing.modules.risk.domain.booking_reserve import summarize as reserve_summary


@dataclass(frozen=True)
class Realization:
    lots: int
    expected: Decimal
    realized: Decimal


@dataclass(frozen=True)
class Calibration(Realization):
    months: int
    factor: Decimal
    positive_months: int
    limited: bool


def calibrate(policy: BookingFunding, history: list[Realization]) -> Calibration:
    """Scale gross benefit, never the invoice. Each observation is a matched close."""
    window = history[-policy.lookback:]
    lots = sum(x.lots for x in window)
    expected = sum((x.expected for x in window), ZERO)
    realized = sum((x.realized for x in window), ZERO)
    prior = Decimal(policy.prior_bps).scaleb(-4)
    factor = prior
    positive = sum(x.lots > 0 and x.realized > 0 for x in window)
    if expected > 0:
        # The prior represents prior_lots at the observed mean predicted gross benefit.
        factor = (policy.prior_lots * prior + lots * realized / expected) / (
            policy.prior_lots + lots
        )
    # Simultaneous lots can share a single outage. One good close cannot raise the prior.
    bounded = min(Decimal(1), max(ZERO, factor))
    limited = positive < 2 and bounded > prior
    applied = (prior if limited else bounded).quantize(PRECISION)
    return Calibration(lots, expected, realized, len(window), applied, positive, limited)


@dataclass(frozen=True)
class Gift:
    role: Payer
    line: int
    recipient: Payer
    target: int
    standby: bool
    amount: Decimal


@dataclass(frozen=True)
class FundedLine:
    requested: int
    reserved: int
    buyer_room: Decimal
    maker_room: Decimal
    buyer_charge: Decimal
    maker_charge: Decimal


@dataclass(frozen=True)
class FundingMonth:
    calibration: Calibration
    lines: list[FundedLine]
    gifts: list[Gift]
    declined_fees: int
    declined_work: int
    unfunded: Decimal
    pool: Annotated[ReserveMonth | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class FundingAudit:
    requested: int
    reserved: int
    declined_fees: int
    declined_work: int
    unfunded: Decimal
    donated: Decimal
    raw_net: Decimal
    pool: Annotated[ReserveAudit | None, Field(exclude_if=lambda v: v is None)] = None


def summarize(months: list[FundingMonth], plans: list[BackupDecision]) -> FundingAudit:
    pools = [m.pool for m in months if m.pool]
    return FundingAudit(
        sum(line.requested for m in months for line in m.lines),
        sum(line.reserved for m in months for line in m.lines),
        sum(m.declined_fees for m in months),
        sum(m.declined_work for m in months),
        sum((m.unfunded for m in months), ZERO),
        sum((g.amount for m in months for g in m.gifts), ZERO),
        sum((q.raw_net if q.raw_net is not None else q.net for p in plans for q in p.selected),
            ZERO),
        reserve_summary(pools) if pools else None,
    )


class Prepayment:
    """One independent replay. No carry of unspent permissions or unpaid bills."""

    def __init__(
        self, policy: BookingFunding, ranking: Ranking = "HORIZON", skip_month: int | None = None
    ) -> None:
        self.pledges = policy.pledges or ()
        self.pool = ReserveLedger(policy.pool, ranking, skip_month) if policy.pool else None
        self.given: dict[Party, Decimal] = {}

    def confirm(
        self,
        *,
        month: int,
        calibration: Calibration,
        requested: list[int],
        predicted: list[int],
        protected: list[int],
        plan: BackupDecision,
        buyer_room: list[Decimal],
        maker_room: list[Decimal],
        share: Decimal,
        booking: Decimal,
        work: int,
        outlook: Outlook | None = None,
    ) -> tuple[FundingMonth, BackupDecision]:
        count = len(requested)
        room: dict[Party, Decimal] = {}
        allowance: dict[Party, Decimal] = {}
        for i in range(count):
            room["buyer", i] = buyer_room[i]
            room["maker", i] = maker_room[i]
        charges = dict.fromkeys(room, ZERO)
        # A donor must retain the funds needed for their own proposed seats and inputs.
        own = dict.fromkeys(room, ZERO)
        for i, n in enumerate(requested):
            own["buyer", i] = n * booking * share
            own["maker", i] = n * booking * (1 - share)
        for q in plan.selected:
            own["buyer", q.buyer - 1] += q.fee * share
            own["maker", q.maker - 1] += q.fee * (1 - share) + work
        for p in self.pledges:
            key = (p.role, p.line - 1)
            if p.start <= month <= (p.through or 120):
                allowance[key] = max(ZERO, min(
                    Decimal(p.monthly), p.limit - self.given.get(key, ZERO), room[key] - own[key]
                ))

        gifts: list[Gift] = []
        declined_work = 0
        surplus = {key: room[key] - value for key, value in own.items()}

        def accept(
            buyer: int, maker: int, fee: Decimal, standby: bool, budget: Decimal = ZERO
        ) -> tuple[Decimal, Decimal] | None:
            nonlocal declined_work
            cost = work if standby else 0
            if room["maker", maker] < cost:
                declined_work += 1
                return None
            # Stage a whole lot. Roll back both shares and all promised gifts on a shortfall.
            debit: dict[Party, Decimal] = {}
            proposed: list[Gift] = []
            grants: dict[Party, Decimal] = {}
            gaps = []
            shares: dict[Party, Decimal] = {
                ("buyer", buyer): fee * share, ("maker", maker): fee * (1 - share)
            }
            for payer, due in shares.items():
                available = room[payer] - (cost if payer[0] == "maker" else 0)
                debit[payer] = min(due, available)
                missing = due - debit[payer]
                if missing <= 0:
                    gaps.append(ZERO)
                    continue
                for donor, limit in allowance.items():
                    amount = min(missing, limit - grants.get(donor, ZERO))
                    if amount <= 0:
                        continue
                    grants[donor] = grants.get(donor, ZERO) + amount
                    proposed.append(
                        Gift(donor[0], donor[1] + 1, payer[0], payer[1] + 1, standby, amount)
                    )
                    missing -= amount
                    if not missing:
                        break
                gaps.append(missing)
            if sum(gaps) > budget:
                return gaps[0], gaps[1]
            room["maker", maker] -= cost
            gifts.extend(proposed)
            for party, paid in grants.items():
                allowance[party] -= paid
                self.given[party] = self.given.get(party, ZERO) + paid
                debit[party] = debit.get(party, ZERO) + paid
            if sum(debit.values()) + sum(gaps) != fee:
                raise AssertionError("booking must be fully prepaid exactly once")
            for party, paid in debit.items():
                charges[party] += paid
                room[party] -= paid
                if room[party] < 0:
                    raise AssertionError("payment exceeded available funds")
            return gaps[0], gaps[1]

        # Protected lots, forecast demand, then buffer. Rotate equal claims every month.
        primary = sorted(
            (lot >= protected[i], lot >= predicted[i], lot, (i - month + 1) % count, i)
            for i, n in enumerate(requested) for lot in range(n)
        )
        reserved = [0] * count
        accepted: set[int] = set()
        declined_fees = 0
        unfunded = ZERO
        pending: list[tuple[Cancellation, int, Decimal]] = []

        def submit(i: int, j: int, lot: int, fee: Decimal, idx: int = -1) -> None:
            nonlocal declined_fees, unfunded
            standby = idx >= 0
            parts = accept(i, j, fee, standby)
            if parts is None:
                return
            gap = parts[0] + parts[1]
            if gap:
                declined_fees += int(standby)
                unfunded += gap
                if self.pool:
                    assert outlook
                    claim = outlook.estimate(
                        self.pool.policy, i, j, lot, lot <= protected[i], fee, gap,
                        plan.selected[idx].net if standby else None, reserved[i],
                    )
                    pending.append((claim, idx, fee))
            elif standby:
                accepted.add(idx)
            else:
                reserved[i] += 1

        for _, _, lot, _, i in primary:
            submit(i, i, lot + 1, booking)
        for idx, q in enumerate(plan.selected):
            submit(q.buyer - 1, q.maker - 1, q.lot, q.fee, idx)
        pool = self.pool
        record = None
        if pool:
            affected = len({c.buyer for c, _, _ in pending})
            remaining = budget = pool.budget(month, affected)
            reviews = []
            pending.sort(key=lambda x: pool.priority(x[0], month))
            for claim, idx, fee in pending:
                i, j = claim.buyer - 1, claim.maker - 1
                value = claim.immediate if pool.ranking == "NOW" else claim.projected
                working = not claim.standby or room["maker", j] >= work
                useful = claim.protected or value > 0 or pool.ranking == "ROTATE"
                if working and useful and remaining:
                    parts = accept(i, j, fee, claim.standby, remaining)
                    if parts is not None:
                        cost = parts[0] + parts[1]
                        if cost <= remaining:
                            remaining -= cost
                            unfunded -= claim.shortfall
                            claim = replace(
                                claim, shortfall=cost, buyer_paid=parts[0], maker_paid=parts[1]
                            )
                            if claim.standby:
                                accepted.add(idx)
                                declined_fees -= 1
                            else:
                                reserved[i] += 1
                reviews.append(claim)
            record = pool.close(month, affected, budget, reviews, surplus)
        issued = [q for idx, q in enumerate(plan.selected) if idx in accepted]
        lines = [
            FundedLine(
                n, reserved[i], buyer_room[i], maker_room[i], charges["buyer", i],
                charges["maker", i],
            )
            for i, n in enumerate(requested)
        ]
        return (
            FundingMonth(calibration, lines, gifts, declined_fees, declined_work, unfunded, record),
            replace(plan, selected=issued),
        )
