"""Size a renewed portfolio and release additional headroom inside approved bounds."""

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from itertools import groupby

from cooperative_clearing.modules.clearing.domain.early_warning import Payment, trace_payments
from cooperative_clearing.modules.risk.domain.reserve import (
    ZERO,
    ReserveRules,
    ReserveTrial,
    _units,
    reserve_trial,
)
from cooperative_clearing.modules.risk.domain.types import risk_error


@dataclass(frozen=True)
class PortfolioPeak:
    amount: Decimal
    groups: list[str]
    scenarios: int


@dataclass(frozen=True)
class ReserveAdjustment:
    peak: PortfolioPeak
    current_need: Decimal
    future_buffer: Decimal
    raw_target: Decimal
    effective_target: Decimal
    above_ceiling: Decimal
    member_cap: Decimal
    group_cap: Decimal
    base_allocation: Decimal
    extra_allocation: Decimal
    base_secondary: Decimal
    state: str
    method: str = "adaptive-reserve-v1"


def portfolio_peak(
    payments: list[Payment],
    active: set[str],
    groups: dict[str, str],
    opening: dict[str, Decimal] | None = None,
) -> PortfolioPeak:
    """Worst eligible funding gap for single groups and directly trading pairs.

    Renewed contracts have the same dates and amounts, with no inherited late
    flags or grant credits. Score only members whose incoming flows change.
    """
    with localcontext(prec=80):
        reference = trace_payments(
            [replace(p, delayed=False) for p in payments], buffer=ZERO, opening=opening
        )
        cash = (
            opening
            if opening is not None
            else {r.member_id: r.opening_required for r in reference.members}
        )

        def group(m: str) -> str:
            return groups.get(m, m)

        payers = {group(p.payer) for p in payments}
        adjacent: dict[str, set[str]] = defaultdict(set)
        flows: dict[str, list[Payment]] = defaultdict(list)
        for p in sorted(payments, key=lambda p: (p.deadline, p.key)):
            a, b = group(p.payer), group(p.recipient)
            if a != b and b in payers:
                first, second = sorted((a, b))
                adjacent[first].add(second)
            flows[p.payer].append(p)
            flows[p.recipient].append(p)
        totals = {g: ZERO for g in payers}
        by_recipient: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        correction: dict[tuple[str, str], Decimal] = defaultdict(Decimal)

        for m, rows in flows.items():
            if m not in active:
                continue
            own = group(m)
            # Sources in the member's own group can never cause a grant to it.
            sources = {group(p.payer) for p in rows if p.recipient == m} - {own}
            if not sources:
                continue
            pairs = [(a, b) for a in sources for b in adjacent[a] & sources]
            single = {a: ZERO for a in sources}
            joint = {pair: ZERO for pair in pairs}
            receipts: dict[str, Decimal] = defaultdict(Decimal)
            net = -cash[m]
            for _, batch in groupby(rows, key=lambda p: p.deadline):
                day = list(batch)
                due = sum((p.amount for p in day if p.payer == m), ZERO)
                net += due
                if due:
                    for a in sources:
                        single[a] = max(single[a], net + receipts[a])
                    for a, b in pairs:
                        joint[a, b] = max(joint[a, b], net + receipts[a] + receipts[b])
                for p in day:
                    if p.recipient == m:
                        receipts[group(p.payer)] += p.amount
                        net -= p.amount
            for a, value in single.items():
                totals[a] += value
                by_recipient[a, own] += value
            for (a, b), value in joint.items():
                # Replace two individual maxima by the joint maximum on the same day.
                correction[a, b] += value - single[a] - single[b]

        worst = ZERO
        failed: list[str] = []
        count = len(payers)
        for a in sorted(payers):
            if totals[a] > worst:
                worst, failed = totals[a], [a]
        for a in sorted(adjacent):
            for b in sorted(adjacent[a]):
                count += 1
                # Neither of the stopped groups may receive aid from this shock.
                value = (
                    totals[a]
                    + totals[b]
                    - by_recipient[a, b]
                    - by_recipient[b, a]
                    + correction[a, b]
                )
                if value > worst:
                    worst, failed = value, [a, b]
        return PortfolioPeak(worst, failed, count)


def reserve_target(
    rules: ReserveRules, held: Decimal, current: Decimal, peak: PortfolioPeak | None
) -> tuple[Decimal, Decimal, Decimal]:
    """Return the uncapped target, authorized target and prospective buffer."""
    if not rules.adaptive:
        return rules.target, rules.target, ZERO
    if peak is None:
        raise risk_error("RESERVE_INCONSISTENT", 409)
    with localcontext(prec=80):
        tail = rules.adaptive.future_waves * peak.amount
        raw = max(rules.target, rules.protected_floor + held + current + tail)
        return raw, min(raw, rules.adaptive.target_ceiling), tail


def _scaled_cap(
    base: Decimal, ceiling: Decimal, spare: Decimal, buffer: Decimal, scale: int
) -> Decimal:
    if spare <= 0:
        return base
    if spare >= buffer:
        return ceiling
    extra = (_units(ceiling - base, scale) * _units(spare, scale)) // _units(buffer, scale)
    return base + Decimal(extra).scaleb(-scale)


def _combine(base: ReserveTrial, extra: ReserveTrial) -> ReserveTrial:
    grants = []
    for first, second in zip(base.grants, extra.grants, strict=True):
        if (
            first.member_id != second.member_id
            or first.gap != second.gap
            or first.covered + first.amount != second.covered
        ):
            raise risk_error("RESERVE_INCONSISTENT", 409)
        sources = first.sources.copy()
        for key, n in second.sources.items():
            sources[key] = sources.get(key, ZERO) + n
        grants.append(
            replace(
                first,
                amount=first.amount + second.amount,
                sources=sources,
                reason=second.reason if first.covered + first.amount < first.gap else first.reason,
            )
        )
    return replace(
        base,
        grants=grants,
        allocated=base.allocated + extra.allocated,
        cap_shortfall=extra.cap_shortfall,
        budget_shortfall=extra.budget_shortfall,
        secondary_after=extra.secondary_after,
        affected_after=extra.affected_after,
    )


def assess_reserve(
    payments: list[Payment],
    *,
    active: set[str],
    groups: dict[str, str],
    stops: set[str],
    rules: ReserveRules | None,
    balance: Decimal,
    held: Decimal,
    spent: dict[str, Decimal],
    covered: dict[str, Decimal],
    scale: int,
    paid_sources: dict[str, Decimal] | None = None,
    opening: dict[str, Decimal] | None = None,
    peak: PortfolioPeak | None = None,
) -> tuple[ReserveTrial, ReserveAdjustment | None]:
    """Use real cash for grants. A scenario must never alter the top-up target."""
    with localcontext(prec=80):
        if not 0 <= held <= balance:
            raise risk_error("RESERVE_INCONSISTENT", 409)
        available = max(ZERO, balance - held - rules.protected_floor) if rules else ZERO

        def run(
            selected: set[str],
            limits: ReserveRules | None,
            budget: Decimal,
            used: dict[str, Decimal],
            credits: dict[str, Decimal],
        ) -> ReserveTrial:
            return reserve_trial(
                payments,
                active=active,
                groups=groups,
                stops=selected,
                rules=limits,
                available=budget,
                spent=used,
                covered=credits,
                paid_sources=paid_sources,
                scale=scale,
                opening=opening,
            )

        base = run(stops, rules, available, spent, covered)
        if not rules or not rules.adaptive:
            return base, None
        plan = rules.adaptive
        if not stops:
            current = base.need - base.excluded_need
        elif any(p.delayed for p in payments):
            actual = run(set(), rules, available, spent, covered)
            current = actual.need - actual.excluded_need
        else:
            current = ZERO
        peak = peak if peak is not None else portfolio_peak(payments, active, groups, opening)
        raw, target, tail = reserve_target(rules, held, current, peak)
        spare = available - base.allocated
        member = _scaled_cap(rules.member_cap, plan.member_ceiling, spare, tail, scale)
        group = _scaled_cap(rules.group_cap, plan.group_ceiling, spare, tail, scale)
        result = base
        state = "BASE"
        if spare and base.cap_shortfall and (member > rules.member_cap or group > rules.group_cap):
            # Keep every base line intact. Apply raised cumulative caps only to
            # the residual gaps after charging the first pass and its sources.
            used = spent.copy()
            credits = covered.copy()
            for line in base.grants:
                used[line.member_id] = used.get(line.member_id, ZERO) + line.amount
                for source, n in line.sources.items():
                    credits[source] = credits.get(source, ZERO) + n
            raised = replace(
                rules, target=plan.target_ceiling, member_cap=member, group_cap=group, adaptive=None
            )
            extra = run(stops, raised, spare, used, credits)
            if (
                extra.secondary_after < base.secondary_after
                and extra.affected_after <= base.affected_after
            ):
                result = _combine(base, extra)
                state = "EXTENDED"
            elif extra.allocated:
                state = "NO_GAIN"
                member, group = rules.member_cap, rules.group_cap
        if (
            result.allocated > available
            or result.need
            != result.allocated
            + result.excluded_need
            + result.cap_shortfall
            + result.budget_shortfall
        ):
            raise risk_error("RESERVE_INCONSISTENT", 409)
        return result, ReserveAdjustment(
            peak,
            current,
            tail,
            raw,
            target,
            raw - target,
            member,
            group,
            base.allocated,
            result.allocated - base.allocated,
            base.secondary_after,
            state,
        )
