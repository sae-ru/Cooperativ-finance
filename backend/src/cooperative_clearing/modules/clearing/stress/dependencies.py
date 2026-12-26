"""Matched four-week schedules with supplier choice and single-payer shocks."""

from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from cooperative_clearing.modules.clearing.domain.early_warning import (
    Payment,
    marginal_bilateral,
    trace_payments,
)
from cooperative_clearing.modules.clearing.domain.engine import ClearingInput, ClearingInputEntry
from cooperative_clearing.modules.clearing.stress.benchmark import POLICY, checked_plan, entry
from cooperative_clearing.modules.clearing.stress.market import FIRST_SHOCK, LAST_SHOCK, Offer


def _choose(orders: list[Offer]) -> list[Offer]:
    # In this experiment fixed deliveries have been accepted before flexible orders.
    pairs: dict[tuple[str, str], list[ClearingInputEntry]] = defaultdict(list)

    def record(o: Offer) -> ClearingInputEntry:
        return entry(o.key, o.buyer, o.supplier, o.amount)

    def add(o: Offer) -> None:
        pairs[o.buyer, o.supplier].append(record(o))

    def extra(o: Offer) -> Decimal:
        pair = (*pairs[o.buyer, o.supplier], *pairs[o.supplier, o.buyer])
        return marginal_bilateral(pair, record(o), POLICY)

    for order in orders:
        if not order.alternative:
            add(order)
    output = []
    for order in orders:
        if order.alternative:
            if order.supplier != order.alternative:
                other = replace(order, supplier=order.alternative)
                if extra(other) > extra(order):
                    order = other
            # An explicit simulated acceptance changes the book for the next order.
            add(order)
        output.append(order)
    return output


def _schedule(batches: list[list[Offer]]) -> tuple[list[Payment], int, int]:
    payments: list[Payment] = []
    volume = cleared = 0
    for week, batch in enumerate(batches):
        due = date(2035, 1, 1) + timedelta(weeks=week)
        plan = checked_plan(
            ClearingInput(
                f"paper-{week}", tuple(entry(o.key, o.buyer, o.supplier, o.amount) for o in batch)
            )
        )
        cleared += int(plan.total_cleared)
        volume += int(plan.total_before)
        payments.extend(
            Payment(o.key, o.buyer, o.supplier, due, Decimal(o.amount), False) for o in batch
        )
    return payments, volume, cleared


def _evaluate(
    schedule: tuple[list[Payment], int, int], opening: dict[str, Decimal]
) -> dict[str, int]:
    payments, volume, cleared = schedule
    payers = sorted({p.payer for p in payments})
    normal = trace_payments(payments, buffer=Decimal(0))
    if normal.direct or normal.secondary:
        raise ArithmeticError("Reference schedule is not funded")
    results: dict[str, int] = {
        "volume": volume,
        "weekly_offsets_total": cleared,
        "opening_without_offsets": sum(int(r.opening_required) for r in normal.members),
        "single_stops": len(payers),
    }
    for buffer in (0, 30):
        shocks = [trace_payments(payments, buffer=Decimal(buffer), stop_member=m) for m in payers]
        results.update(
            {
                f"propagating_stops_buffer_{buffer}": sum(r.affected > 0 for r in shocks),
                f"max_affected_buffer_{buffer}": max(r.affected for r in shocks),
                f"max_secondary_buffer_{buffer}": max(int(r.secondary) for r in shocks),
            }
        )
    fixed = [
        trace_payments(payments, buffer=Decimal(0), stop_member=m, opening=opening) for m in payers
    ]
    results["max_secondary_equal_cash"] = max(int(r.secondary) for r in fixed)
    results["max_affected_equal_cash"] = max(r.affected for r in fixed)
    return results


def compare_dependencies(tape: list[list[Offer]]) -> dict[str, object]:
    baseline = tape[FIRST_SHOCK - 1 : LAST_SHOCK]
    chosen = [_choose(batch) for batch in baseline]
    changed = sum(
        a.supplier != b.supplier
        for old, new in zip(baseline, chosen, strict=True)
        for a, b in zip(old, new, strict=True)
    )
    original = _schedule(baseline)
    guided = _schedule(chosen)
    # Same starting cash for each person under both order books, sufficient for either.
    opening: dict[str, Decimal] = defaultdict(Decimal)
    for schedule in (original, guided):
        for member in trace_payments(schedule[0], buffer=Decimal(0)).members:
            opening[member.member_id] = max(opening[member.member_id], member.opening_required)
    return {
        "equal_opening": int(sum(opening.values())),
        "weeks": len(baseline),
        "changed_suppliers": changed,
        "original": _evaluate(original, opening),
        "guided": _evaluate(guided, opening),
    }
