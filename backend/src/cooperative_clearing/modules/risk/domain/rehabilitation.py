"""Optional experiments on future orders and past principal, with no new cash."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.exchange.domain.workout import payment_targets
from cooperative_clearing.modules.risk.domain.reserve import ZERO, _units


@dataclass(frozen=True, slots=True)
class WorkoutImpact:
    scheduled: Decimal
    postponed: Decimal
    prepaid: Decimal
    shortfall: Decimal
    redirected: Decimal
    matched: Decimal
    received: Decimal
    initial_remaining: Decimal
    recovered: int
    initial_debtors: int


@dataclass
class Trial:
    periods: int
    credit_bps: int
    counter_demand: bool
    scale: int
    groups: dict[str, str]
    # A missed payment never restarts the schedule.
    anchors: dict[str, tuple[int, int]] = field(default_factory=dict)
    initial: dict[str, str] = field(default_factory=dict)

    def installments(self, old: list[Payment], index: int) -> dict[str, Decimal]:
        result = {}
        if self.periods:
            for p in old:
                if not p.partial_allowed:
                    continue
                left = _units(p.amount, self.scale)
                total, start = self.anchors.setdefault(p.key, (left, index))
                count = min(total, self.periods)
                elapsed = index - start
                arrears, targets = payment_targets(total, left, elapsed, count)
                call = arrears + (targets[0] if targets else 0)
                result[p.key] = Decimal(call).scaleb(-self.scale)
        return result

    def admit(
        self,
        old: list[Payment],
        orders: list[Payment],
        start: date,
        stopped: set[str],
        alternatives: dict[str, str],
    ) -> tuple[list[Payment], dict[str, Decimal], Decimal]:
        late = {self.groups.get(p.payer, p.payer) for p in old}
        budgets: dict[str, int] = defaultdict(int)
        claims: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for p in old:
            claims[p.recipient, p.payer] += p.amount
        for p in orders:
            budgets[self.groups.get(p.payer, p.payer)] += _units(p.amount, self.scale)
        for group in late:
            budgets[group] = budgets[group] * self.credit_bps // 10000
        admitted = []
        matched = {}
        redirected = ZERO
        # Admission is independent of routing. Whole orders compete for one group budget.
        for p in sorted(orders, key=lambda p: (p.deadline, p.key)):
            group = self.groups.get(p.payer, p.payer)
            units = _units(p.amount, self.scale)
            if units > budgets[group]:
                continue
            budgets[group] -= units
            if self.counter_demand and p.payer not in stopped:
                # Only the synthetic market supplies willing, equivalent substitutes.
                for supplier in (p.recipient, alternatives.get(p.key)):
                    if not supplier or supplier == p.payer or supplier in stopped:
                        continue
                    available = claims[p.payer, supplier]
                    if available <= ZERO:
                        continue
                    portion = min(p.amount, available)
                    claims[p.payer, supplier] -= portion
                    matched[p.key] = portion
                    if supplier != p.recipient:
                        redirected += p.amount
                    p = replace(p, recipient=supplier, deadline=start)
                    break
            admitted.append(p)
        return admitted, matched, redirected

    def impact(
        self,
        old: list[Payment],
        new: list[Payment],
        unpaid: list[Payment],
        caps: dict[str, Decimal],
        matched: dict[str, Decimal],
        redirected: Decimal,
    ) -> WorkoutImpact:
        left = {p.key: p.amount for p in unpaid}
        scheduled = postponed = shortfall = received = prepaid = ZERO
        for p in old:
            call = caps.get(p.key, p.amount)
            scheduled += call
            postponed += p.amount - call
            prepaid += max(ZERO, p.amount - left.get(p.key, ZERO) - call)
            shortfall += max(ZERO, call - (p.amount - left.get(p.key, ZERO)))
        for p in new:
            received += min(matched.get(p.key, ZERO), p.amount - left.get(p.key, ZERO))
        initial = set(self.initial.values())
        return WorkoutImpact(
            scheduled,
            postponed,
            prepaid,
            shortfall,
            redirected,
            sum(matched.values(), ZERO),
            received,
            sum((left.get(k, ZERO) for k in self.initial), ZERO),
            len(initial - {p.payer for p in unpaid}),
            len(initial),
        )
