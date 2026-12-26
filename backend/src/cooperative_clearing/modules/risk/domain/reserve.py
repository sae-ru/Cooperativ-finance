"""A ring-fenced pool. All amounts are in one valuation unit."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from itertools import groupby

from cooperative_clearing.modules.clearing.domain.early_warning import Payment, trace_payments
from cooperative_clearing.modules.risk.domain.types import exact_amount, risk_error

ZERO = Decimal(0)


@dataclass(frozen=True)
class AdaptiveRules:
    future_waves: int
    target_ceiling: Decimal
    member_ceiling: Decimal
    group_ceiling: Decimal


@dataclass(frozen=True)
class ReserveRules:
    target: Decimal
    protected_floor: Decimal
    member_cap: Decimal
    group_cap: Decimal
    horizon_days: int
    adaptive: AdaptiveRules | None = None

    @property
    def maximum_target(self) -> Decimal:
        return self.adaptive.target_ceiling if self.adaptive else self.target

    def validate(self, scale: int) -> None:
        with localcontext(prec=80):
            limits = [self.target, self.protected_floor, self.member_cap, self.group_cap]
            plan = self.adaptive
            if plan:
                limits.extend([plan.target_ceiling, plan.member_ceiling, plan.group_ceiling])
            for n in limits:
                exact_amount(n, allow_zero=True)
                if n != n.quantize(Decimal(1).scaleb(-scale)):
                    raise risk_error("RESERVE_INVALID")
            if not (
                0 <= self.protected_floor < self.target
                and 0 < self.member_cap <= self.group_cap <= self.target
                and 1 <= self.horizon_days <= 90
                and (
                    not plan
                    or (
                        type(plan.future_waves) is int
                        and 1 <= plan.future_waves <= 12
                        and self.target <= plan.target_ceiling
                        and self.member_cap <= plan.member_ceiling <= plan.group_ceiling
                        and self.group_cap <= plan.group_ceiling <= plan.target_ceiling
                    )
                )
            ):
                raise risk_error("RESERVE_INVALID")


def related_components(edges: Iterable[tuple[str, str]]) -> dict[str, str]:
    neighbors: dict[str, set[str]] = defaultdict(set)
    for a, b in edges:
        neighbors[a].add(b)
        neighbors[b].add(a)
    groups: dict[str, str] = {}
    for root in sorted(neighbors):
        if root in groups:
            continue
        stack = [root]
        while stack:
            current = stack.pop()
            if current not in groups:
                groups[current] = root
                stack.extend(neighbors[current])
    return groups


def _units(value: Decimal, scale: int) -> int:
    steps = value.scaleb(scale)
    if not value.is_finite() or steps < 0 or steps != steps.to_integral_value():
        raise risk_error("RESERVE_INVALID")
    return int(steps)


def _split(needs: dict[str, int], budget: int) -> dict[str, int]:
    """Exact largest remainders with stable tie-breaking. No fractional unit is spent."""
    total = sum(needs.values())
    if budget >= total:
        return needs.copy()
    parts = {k: divmod(n * budget, total) for k, n in needs.items()}
    left = budget - sum(q for q, _ in parts.values())
    extra = set(sorted(parts, key=lambda k: (-parts[k][1], k))[:left])
    return {k: q + int(k in extra) for k, (q, _) in parts.items()}


def suggested_contributions(
    active: set[str], contributed: dict[str, Decimal], missing: Decimal, scale: int
) -> dict[str, Decimal]:
    """Voluntary top-ups. Equalize cumulative confirmed contributions from below."""
    if not active or not missing:
        return {}
    with localcontext(prec=80):
        paid = {m: _units(contributed.get(m, ZERO), scale) for m in sorted(active)}
        remaining = _units(missing, scale)
        low, high = min(paid.values()), min(paid.values()) + remaining + 1
        while high - low > 1:
            level = (low + high) // 2
            if sum(max(0, level - n) for n in paid.values()) <= remaining:
                low = level
            else:
                high = level
        amounts = {m: max(0, low - n) for m, n in paid.items()}
        left = remaining - sum(amounts.values())
        for m, n in paid.items():
            if left and n <= low:
                amounts[m] += 1
                left -= 1
        return {m: Decimal(n).scaleb(-scale) for m, n in amounts.items() if n}


@dataclass(frozen=True)
class Grant:
    member_id: str
    group_id: str
    gap: Decimal
    covered: Decimal
    amount: Decimal
    sources: dict[str, Decimal]
    reason: str


@dataclass(frozen=True)
class ReserveTrial:
    stopped: list[str]
    direct: Decimal
    secondary_unfunded: Decimal
    secondary_paid: Decimal
    secondary_before: Decimal
    secondary_after: Decimal
    affected_before: int
    affected_after: int
    need: Decimal
    allocated: Decimal
    excluded_need: Decimal
    cap_shortfall: Decimal
    budget_shortfall: Decimal
    grants: list[Grant]


def reserve_trial(
    payments: list[Payment],
    *,
    active: set[str],
    groups: dict[str, str],
    stops: set[str],
    rules: ReserveRules | None,
    available: Decimal,
    spent: dict[str, Decimal],
    covered: dict[str, Decimal],
    scale: int,
    paid_sources: dict[str, Decimal] | None = None,
    opening: dict[str, Decimal] | None = None,
) -> ReserveTrial:
    """Lose all selected and already late receipts at once. Keep starting cash fixed."""
    with localcontext(prec=80):
        if not 0 <= scale <= 12:
            raise risk_error("RESERVE_INVALID")
        if rules:
            rules.validate(scale)

        def group(m: str) -> str:
            return groups.get(m, m)

        selected = {group(m) for m in stops}
        stopped = {m for m in active | groups.keys() | stops if group(m) in selected}
        if not stops <= active or (stops and not stopped.intersection(p.payer for p in payments)):
            raise risk_error("RESERVE_SCENARIO_INVALID")
        blocked = selected | {group(p.payer) for p in payments if p.delayed}
        book = sorted(
            (replace(p, delayed=True) if p.payer in stopped else p for p in payments),
            key=lambda p: (p.deadline, p.key),
        )
        reference = trace_payments(book, buffer=ZERO, opening=opening)
        cash = (
            opening
            if opening is not None
            else {m.member_id: m.opening_required for m in reference.members}
        )
        # A receipt due today cannot fund today's deadline. Remember only lost
        # sources preceding the peak shortfall, never a later unpaid invoice.
        net: dict[str, Decimal] = defaultdict(Decimal)
        lost: dict[str, list[Payment]] = defaultdict(list)
        gaps: dict[str, Decimal] = {}
        cutoffs: dict[str, int] = {}
        for _, batch in groupby(book, key=lambda p: p.deadline):
            rows = list(batch)
            for p in rows:
                m = p.payer
                if not p.delayed:
                    net[m] += p.amount
                    if net[m] - cash[m] > gaps.get(m, ZERO):
                        gaps[m] = net[m] - cash[m]
                        cutoffs[m] = len(lost[m])
            for p in rows:
                if p.delayed:
                    lost[p.recipient].append(p)
                else:
                    net[p.recipient] -= p.amount
        used: dict[str, Decimal] = defaultdict(Decimal)
        for m, value in spent.items():
            used[group(m)] += value
        needs: dict[str, dict[str, int]] = defaultdict(dict)
        prior: dict[str, Decimal] = {}
        reasons = {}
        for m, gap in gaps.items():
            prior[m] = min(
                gap,
                sum((min(p.amount, covered.get(p.key, ZERO)) for p in lost[m][: cutoffs[m]]), ZERO),
            )
            if m not in active or group(m) in blocked:
                reasons[m] = "EXCLUDED"
            elif not rules:
                reasons[m] = "NO_RULES"
            elif prior[m] == gap:
                reasons[m] = "COVERED"
            else:
                need = min(gap - prior[m], max(ZERO, rules.member_cap - spent.get(m, ZERO)))
                needs[group(m)][m] = _units(need, scale)
        amounts: dict[str, int] = {}
        weights: dict[str, int] = {}
        if rules:
            weights = {
                g: min(sum(values.values()), _units(max(ZERO, rules.group_cap - used[g]), scale))
                for g, values in needs.items()
            }
            budgets = _split(weights, _units(available, scale))
            for g, budget in budgets.items():
                amounts.update(_split(needs[g], budget))
        grants = []
        confirmed = cash.copy()
        before = cash.copy()
        after = cash.copy()
        for m in sorted(gaps):
            amount = Decimal(amounts.get(m, 0)).scaleb(-scale)
            balance = amount
            sources = {}
            for p in lost[m][: cutoffs[m]]:
                portion = min(balance, max(ZERO, p.amount - covered.get(p.key, ZERO)))
                if portion:
                    sources[p.key] = portion
                    balance -= portion
            if balance or amount + prior[m] > gaps[m]:
                raise risk_error("RESERVE_INCONSISTENT", 409)
            if paid_sources:
                confirmed[m] += min(
                    gaps[m],
                    sum(
                        (
                            min(p.amount, paid_sources.get(p.key, ZERO))
                            for p in lost[m][: cutoffs[m]]
                        ),
                        ZERO,
                    ),
                )
            before[m] += prior[m]
            after[m] = before[m] + amount
            reason = reasons.get(m, "FULL")
            if rules and m not in reasons and amount + prior[m] < gaps[m]:
                g = group(m)
                if amounts[m] == needs[g][m]:
                    reason = "MEMBER_CAP"
                elif budgets[g] < weights[g]:
                    reason = "BUDGET"
                else:
                    reason = "GROUP_CAP"
            grants.append(Grant(m, group(m), gaps[m], prior[m], amount, sources, reason))
        paid = trace_payments(book, buffer=ZERO, opening=confirmed) if paid_sources else reference
        baseline = (
            trace_payments(book, buffer=ZERO, opening=before) if any(prior.values()) else reference
        )
        result = trace_payments(book, buffer=ZERO, opening=after)
        allocated = sum((r.amount for r in grants), ZERO)
        need_total = sum((r.gap - r.covered for r in grants), ZERO)
        excluded = sum((r.gap - r.covered for r in grants if r.member_id in reasons), ZERO)
        admissible = Decimal(sum(weights.values())).scaleb(-scale)
        if (
            not ZERO <= allocated <= available
            or result.direct != baseline.direct
            or not allocated <= admissible <= need_total - excluded
        ):
            raise risk_error("RESERVE_INCONSISTENT", 409)
        return ReserveTrial(
            sorted(stopped),
            result.direct,
            reference.secondary,
            paid.secondary,
            baseline.secondary,
            result.secondary,
            baseline.affected,
            result.affected,
            need_total,
            allocated,
            excluded,
            need_total - excluded - admissible,
            admissible - allocated,
            grants,
        )
