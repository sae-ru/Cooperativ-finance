"""Matched order admission and single-payer stress with common personal funding."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from cooperative_clearing.modules.clearing.domain.early_warning import Payment, trace_payments
from cooperative_clearing.modules.clearing.stress.market import FIRST_SHOCK, Offer
from cooperative_clearing.modules.risk.domain.liquidity import liquidity_lines

LIMIT = Decimal(260)
BUDGET = Decimal(150)
ZERO = Decimal(0)


def _payment(order: Offer, day: int) -> Payment:
    return Payment(
        order.key,
        order.buyer,
        order.supplier,
        date(2035, 1, 1) + timedelta(days=day),
        Decimal(order.amount),
        False,
    )


def _admit(
    existing: list[Payment], orders: list[Payment], weight: int | None
) -> tuple[list[Payment], int]:
    # All old contracts survive. Recompute on the accepted prefix after each order.
    book = existing.copy()
    gross: dict[str, Decimal] = defaultdict(Decimal)
    for p in book:
        gross[p.payer] += p.amount
    for p in orders:
        used = gross[p.payer]
        available = LIMIT - used
        if available < p.amount:
            continue
        if weight is not None:
            (line,) = liquidity_lines(
                book,
                {p.payer: used},
                {p.payer: BUDGET},
                debt_limit=LIMIT,
                weight_bps=weight or 1,
                scale=0,
                proposed=(p,),
            )
            # The coverage-only control discards the systemic deduction.
            available = line.available if weight else min(available, BUDGET - line.required)
        if p.amount <= available:
            book.append(p)
            gross[p.payer] += p.amount
    return book, sum(int(p.amount) for p in book[len(existing) :])


def _reserve_trial(
    book: list[Payment], payers: list[str], opening: dict[str, Decimal]
) -> dict[str, int]:
    """Keep orders, initial cash and total extra funding identical in both allocations."""
    gross: dict[str, Decimal] = defaultdict(Decimal)
    for p in book:
        gross[p.payer] += p.amount
    lines = liquidity_lines(book, gross, {}, debt_limit=LIMIT, weight_bps=2500, scale=0)
    target = opening.copy()
    for line in lines:
        target[line.member_id] = max(target[line.member_id], line.stressed)
    extra = int(sum(target.values()) - sum(opening.values()))
    each, remainder = divmod(extra, len(opening))
    uniform = {m: opening[m] + each + int(i < remainder) for i, m in enumerate(sorted(opening))}
    if sum(target.values()) != sum(uniform.values()):
        raise ArithmeticError("Different funding")
    result = {"additional": extra, "recipients": sum(target[m] > opening[m] for m in opening)}
    for mode, cash in (("uniform", uniform), ("targeted", target)):
        misses = [
            trace_payments(book, buffer=ZERO, stop_member=m, opening=cash).secondary for m in payers
        ]
        result[mode + "_max_secondary"] = int(max(misses))
        result[mode + "_spreading_stops"] = sum(v > 0 for v in misses)
    if result["targeted_max_secondary"]:
        raise ArithmeticError("Single-payer coverage insufficient")
    return result


def order_book(
    tape: list[list[Offer]], start_week: int = FIRST_SHOCK
) -> tuple[list[Payment], list[Payment]]:
    # Three existing maturity dates plus one new near-term order per buyer.
    offset = (start_week - FIRST_SHOCK) * 7
    existing = [
        _payment(o, offset + week * 7)
        for week, orders in enumerate(tape[start_week - 1 : start_week + 2])
        for o in orders
    ]
    orders = [_payment(o, offset + 1) for o in tape[start_week + 2] if o.alternative is not None]
    return existing, orders


def compare_liquidity(tape: list[list[Offer]]) -> dict[str, object]:
    existing, orders = order_book(tape)
    modes = {"static": None, "coverage": 0, "dynamic_25": 2500, "dynamic_50": 5000}
    books = {label: _admit(existing, orders, w) for label, w in modes.items()}
    # Same count, deadline and amounts as dynamic_25. Keep the first eligible
    # requests by nominal amount under the static policy, ignoring network position.
    target = Counter(p.amount for p in books["dynamic_25"][0][len(existing) :])
    matched = []
    for p in books["static"][0][len(existing) :]:
        if target[p.amount] > 0:
            matched.append(p)
            target[p.amount] -= 1
    if any(target.values()):
        raise ArithmeticError("Cannot match the amounts of dynamic orders")
    books["matched_25"] = ([*existing, *matched], sum(int(p.amount) for p in matched))
    modes["matched_25"] = None
    opening: dict[str, Decimal] = defaultdict(Decimal)
    minimum = {}
    for label, (book, _) in books.items():
        normal = trace_payments(book, buffer=ZERO)
        if normal.direct or normal.secondary:
            raise ArithmeticError("Unfunded reference")
        minimum[label] = sum(int(m.opening_required) for m in normal.members)
        for m in normal.members:
            opening[m.member_id] = max(opening[m.member_id], m.opening_required)
    payers = sorted({p.payer for p in existing})
    offered = sum(int(p.amount) for p in orders)
    results = {}
    for label, (book, accepted) in books.items():
        impacts = [
            trace_payments(book, buffer=ZERO, stop_member=m, opening=opening) for m in payers
        ]
        results[label] = {
            "weight_bps": modes[label],
            "accepted": accepted,
            "declined": offered - accepted,
            "orders": len(book) - len(existing),
            "minimum_opening": minimum[label],
            "max_secondary": max(int(r.secondary) for r in impacts),
            "sum_secondary": sum(int(r.secondary) for r in impacts),
            "max_affected": max(r.affected for r in impacts),
        }
    return {
        "limit": int(LIMIT),
        "budget": int(BUDGET),
        "existing": sum(int(p.amount) for p in existing),
        "offered": offered,
        "new_orders": len(orders),
        "matched_substitutions": len(
            {p.key for p in matched} - {p.key for p in books["dynamic_25"][0]}
        ),
        "single_stops": len(payers),
        "common_opening": int(sum(opening.values())),
        "reserve_trial_static_book": _reserve_trial(books["static"][0], payers, opening),
        "scenarios": results,
    }
