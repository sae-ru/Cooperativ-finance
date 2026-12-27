"""Exact comparison of small baskets of voluntary, like-for-like future purchases."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from itertools import combinations

from cooperative_clearing.modules.clearing.domain.arrears import settle_period
from cooperative_clearing.modules.clearing.domain.early_warning import ZERO, Payment
from cooperative_clearing.modules.risk.domain.production import (
    Order,
    Period,
    ProductionPlan,
    Projection,
    prepare,
)
from cooperative_clearing.modules.risk.domain.types import risk_error

MAX_ORDERS = 6


@dataclass(frozen=True, slots=True)
class Switch:
    order: Payment
    maker: str
    quantity: Decimal
    resources: tuple[str, ...]
    dispatch: tuple[date, date] | None = None


@dataclass(frozen=True, slots=True)
class PaymentImpact:
    extra_debt: Decimal
    late: int


@dataclass(frozen=True, slots=True)
class DemandOutcome:
    chosen: list[str]
    arrears: Decimal
    repaid: Decimal
    redirected: Decimal
    lost: dict[str, Decimal]
    shifted: Decimal
    new_debtors: int
    delayed_payments: int
    used: dict[str, Decimal]
    impact: dict[str, PaymentImpact]
    production: Projection | None = None


@dataclass(frozen=True, slots=True)
class Search:
    baseline: DemandOutcome
    unconstrained: DemandOutcome
    capacity_only: DemandOutcome
    eligible: list[DemandOutcome]
    checked: int
    over_capacity: int
    unsafe: int
    first_window: DemandOutcome | None = None
    blocked: dict[str, int] = field(default_factory=dict)

    @property
    def best(self) -> DemandOutcome:
        return self.eligible[0] if self.eligible else self.baseline


@dataclass
class _Ledger:
    arrears: Decimal
    debt: dict[str, Decimal]
    receipts: dict[str, Decimal]
    reverse: dict[tuple[str, str], Decimal]
    flows: dict[str, list[tuple[date, Decimal]]]
    unpaid: dict[str, Decimal]
    payers: dict[str, str]


def _run(
    rows: list[Payment], opening: dict[str, Decimal], start: date, end: date, stopped: set[str]
) -> _Ledger:
    flows: dict[str, list[tuple[date, Decimal]]] = {}
    result = settle_period(rows, opening, start, end, stopped, payments_by_day=flows)
    return _ledger(rows, flows, {p.key: p.amount for p in result.unpaid})


def _ledger(
    rows: list[Payment], flows: dict[str, list[tuple[date, Decimal]]], unpaid: dict[str, Decimal]
) -> _Ledger:
    debt: dict[str, Decimal] = defaultdict(Decimal)
    for p in rows:
        if p.key in unpaid:
            debt[p.payer] += unpaid[p.key]
    receipts: dict[str, Decimal] = defaultdict(Decimal)
    reverse: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for p in rows:
        amount = sum((v for _, v in flows.get(p.key, ())), ZERO)
        receipts[p.recipient] += amount
        if p.delayed:
            reverse[p.payer, p.recipient] += amount
    return _Ledger(
        sum(debt.values(), ZERO),
        debt,
        receipts,
        reverse,
        flows,
        unpaid,
        {p.key: p.payer for p in rows},
    )


def _cutoff(rows: list[Payment], final: _Ledger, through: date) -> _Ledger:
    """Read the same payment history at an earlier date without resetting anyone's cash."""
    due = [p for p in rows if p.deadline <= through]
    flows = {
        k: [(day, n) for day, n in entries if day <= through]
        for k, entries in final.flows.items()
        if entries[0][0] <= through
    }
    unpaid = {}
    for p in due:
        balance = p.amount - sum((n for _, n in flows.get(p.key, ())), ZERO)
        if balance:
            unpaid[p.key] = balance
    return _ledger(due, flows, unpaid)


def payment_late(before: list[tuple[date, Decimal]], after: list[tuple[date, Decimal]]) -> bool:
    """A final catch-up must not hide a missed intermediate cutoff."""
    paid = due = ZERO
    j = 0
    for day, delta in before:
        due += delta
        while j < len(after) and after[j][0] <= day:
            paid += after[j][1]
            j += 1
        if paid < due:
            return True
    return False


def _score(
    base: _Ledger,
    current: _Ledger,
    selection: tuple[Switch, ...],
    limits: dict[str, Decimal],
    loss_bps: int,
) -> tuple[DemandOutcome, bool, bool]:
    used: dict[str, Decimal] = defaultdict(Decimal)
    switched: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for s in selection:
        switched[s.maker, s.order.payer] += s.order.amount - current.unpaid.get(s.order.key, ZERO)
        for key in s.resources:
            used[key] += s.quantity
    fits = all(value <= limits[key] for key, value in used.items())
    gains = {
        pair: min(amount, max(ZERO, current.reverse.get(pair, ZERO) - base.reverse.get(pair, ZERO)))
        for pair, amount in switched.items()
    }
    lost = {
        m: value - current.receipts.get(m, ZERO)
        for m, value in base.receipts.items()
        if value > current.receipts.get(m, ZERO)
    }
    extra = {
        m: v - base.debt.get(m, ZERO) for m, v in current.debt.items() if v > base.debt.get(m, ZERO)
    }
    late = Counter(
        base.payers[k] for k, v in base.flows.items() if payment_late(v, current.flows.get(k, []))
    )
    impact = {
        m: PaymentImpact(extra.get(m, ZERO), late[m]) for m in sorted(extra.keys() | late.keys())
    }
    shifted = sum(extra.values(), ZERO)
    delays = late.total()
    outcome = DemandOutcome(
        [s.order.key for s in selection],
        current.arrears,
        sum(gains.values(), ZERO),
        sum((s.order.amount for s in selection), ZERO),
        lost,
        shifted,
        len(current.debt.keys() - base.debt.keys()),
        delays,
        dict(used),
        impact,
    )
    safe = (
        not delays
        and not shifted
        and all(value * 10000 <= base.receipts[m] * loss_bps for m, value in lost.items())
        and all(s.order.key not in current.unpaid for s in selection)
    )
    return outcome, fits, safe


def _period(
    day: date, outcome: DemandOutcome, ledger: _Ledger, plan: Projection, funds: Decimal
) -> Period:
    margin = plan.margin - sum((ledger.unpaid.get(b.order, ZERO) for b in plan.batches), ZERO)
    return Period(
        day,
        outcome.arrears,
        outcome.repaid,
        outcome.shifted,
        outcome.new_debtors,
        outcome.delayed_payments,
        sum(outcome.lost.values(), ZERO),
        funds,
        margin,
    )


def _rank(o: DemandOutcome) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, int, list[str]]:
    return (
        o.arrears,
        -o.repaid,
        sum(o.lost.values(), ZERO),
        o.production.total_cost if o.production else ZERO,
        o.redirected,
        len(o.chosen),
        o.chosen,
    )


def _improves(
    base: _Ledger, current: _Ledger, subset: tuple[Switch, ...], stopped: set[str]
) -> bool:
    return current.arrears < base.arrears and all(
        current.reverse.get((s.maker, s.order.payer), ZERO)
        > base.reverse.get((s.maker, s.order.payer), ZERO)
        and s.maker not in stopped
        and s.order.payer not in stopped
        for s in subset
    )


def optimize(
    contracts: list[Payment],
    orders: list[Switch],
    limits: dict[str, Decimal],
    cash: dict[str, Decimal],
    start: date,
    end: date,
    *,
    max_loss_bps: int,
    stopped: set[str] | None = None,
    production: ProductionPlan | None = None,
    scale: int = 2,
) -> Search:
    """Enumerate each subset once. Never release the old route's capacity for reuse."""
    with localcontext(prec=80):
        stopped = stopped or set()
        if (
            len(orders) > MAX_ORDERS
            or (
                production is not None
                and (
                    (end - start).days != 83
                    or any(s.order.deadline > start + timedelta(days=27) for s in orders)
                )
            )
            or not 0 <= max_loss_bps <= 10000
            or not 0 <= (end - start).days <= 90
            or any(not n.is_finite() or n < 0 for n in limits.values())
            or any(
                not s.quantity.is_finite()
                or s.quantity <= 0
                or not s.resources
                or len(set(s.resources)) != len(s.resources)
                or not set(s.resources) <= limits.keys()
                or s.order.delayed
                or s.order.deadline < start
                or s.maker in {s.order.payer, s.order.recipient}
                for s in orders
            )
        ):
            raise risk_error("DEMAND_INVALID")
        orders = sorted(orders, key=lambda s: s.order.key)
        rows = contracts + [s.order for s in orders]
        opening = cash.copy()
        for m in [p.payer for p in rows] + [p.recipient for p in rows] + [s.maker for s in orders]:
            opening.setdefault(m, ZERO)
        schedule = None
        original = None
        initial = opening.copy()
        checkpoints = []
        if production:
            specs = [
                Order(
                    s.order.key,
                    s.order.recipient,
                    s.maker,
                    s.quantity,
                    s.order.amount,
                    s.dispatch or (s.order.deadline, s.order.deadline),
                )
                for s in orders
            ]
            schedule = prepare(production, specs, start, scale)
            original, reason = schedule.allocate(set(), initial)
            if reason:
                raise risk_error("PRODUCTION_BASELINE_" + reason.upper(), 409)
            checkpoints = [start + timedelta(days=n) for n in (27, 55)]
        base = _run(rows, initial, start, end, stopped)
        earlier = [_cutoff(rows, base, d) for d in checkpoints]
        baseline = DemandOutcome([], base.arrears, ZERO, ZERO, {}, ZERO, 0, 0, {}, {}, original)
        if original:
            for day, ledger in zip([*checkpoints, end], [*earlier, base], strict=True):
                original.periods.append(
                    _period(
                        day,
                        replace(baseline, arrears=ledger.arrears),
                        ledger,
                        original,
                        sum(initial.values(), ZERO),
                    )
                )
        first = baseline if production else None
        best_short: DemandOutcome | None = None
        blocked: Counter[str] = Counter()
        unconstrained = capacity_only = baseline
        eligible = []
        checked = 1
        over = unsafe = 0

        def raw(o: DemandOutcome) -> tuple[Decimal, Decimal, Decimal]:
            return (-o.repaid, o.arrears, o.redirected)

        for size in range(1, len(orders) + 1):
            for subset in combinations(orders, size):
                checked += 1
                target = {s.order.key: s.maker for s in subset}
                trial = contracts + [
                    replace(s.order, recipient=target[s.order.key])
                    if s.order.key in target
                    else s.order
                    for s in orders
                ]
                available = opening.copy()
                projection = None
                if schedule:
                    projection, reason = schedule.allocate(set(target), available)
                    if reason:
                        blocked[reason] += 1
                        continue
                current = _run(trial, available, start, end, stopped)
                outcome, fits, safe = _score(base, current, subset, limits, max_loss_bps)
                if projection:
                    outcome = replace(outcome, production=projection)
                    funds = sum(available.values(), ZERO)
                    short_ok = False
                    for i, (day, reference) in enumerate(zip(checkpoints, earlier, strict=True)):
                        snap = _cutoff(trial, current, day)
                        short, _, safe_then = _score(reference, snap, subset, limits, max_loss_bps)
                        projection.periods.append(_period(day, short, snap, projection, funds))
                        if not i:
                            short_ok = (
                                safe_then and fits and _improves(reference, snap, subset, stopped)
                            )
                            short = replace(short, production=projection)
                            if short_ok and (
                                best_short is None or _rank(short) < _rank(best_short)
                            ):
                                best_short = short
                                first = outcome
                        safe = safe and safe_then
                    projection.periods.append(_period(end, outcome, current, projection, funds))
                    if short_ok and not (safe and _improves(base, current, subset, stopped)):
                        blocked["no_long_gain" if safe else "later_risk"] += 1
                if outcome.repaid and raw(outcome) < raw(unconstrained):
                    unconstrained = outcome
                if not fits:
                    over += 1
                    continue
                if outcome.repaid and raw(outcome) < raw(capacity_only):
                    capacity_only = outcome
                if not safe:
                    unsafe += 1
                    continue
                if _improves(base, current, subset, stopped):
                    eligible.append(outcome)
        eligible.sort(key=_rank)
        return Search(
            baseline,
            unconstrained,
            capacity_only,
            eligible,
            checked,
            over,
            unsafe,
            first,
            dict(blocked),
        )
