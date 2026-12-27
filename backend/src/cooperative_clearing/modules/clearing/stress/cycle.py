"""Paired additional demand, working capital and material supply after a relapse."""

from collections import Counter
from dataclasses import replace
from decimal import Decimal
from typing import Any

from cooperative_clearing.modules.clearing.domain.arrears import Settlement
from cooperative_clearing.modules.clearing.stress.demand import recovery_cases
from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.reserve import portfolio
from cooperative_clearing.modules.risk.domain.cycle import Bid, CycleTerms, Market, Search, evaluate


# These are experimental quotes for new demand, not parameter defaults for a node.
def _terms(
    advance: int, line: int, *, price: int = 2, limit: int = 9, lead: int = 5, buffer: bool = False
) -> CycleTerms:
    return CycleTerms.model_validate(
        {
            "materials": [{"code": "A", "unit": "pack", "stock": 12, "price": 2}],
            "shift": {"code": "M", "day": 1, "minutes": 5, "rate": 1},
            "job": {
                "machine": "M",
                "day": 1,
                "minutes": 1,
                "setup": 2,
                "extra": 2,
                "parts": {"A": 4},
            },
            "restock": {
                "A": {"return_bps": 2500, "price": price, "lead_days": lead, "limit": limit}
            },
            "repeat_capacity": 3,
            "wear_per_minute": "0.2",
            "advance_bps": advance,
            "line_limit": line,
            "fee_bps": 500 if line else 0,
            "own_limit": 12,
            "require_buffer": buffer,
        }
    )


def _actors(opening: Settlement) -> tuple[str, str, list[Bid]]:
    overdue: Counter[str] = Counter()
    for p in opening.unpaid:
        overdue[p.payer] += int(p.amount)
    # Use only balances at entry, without peeking at later payment outcomes.
    ranking = sorted(opening.cash, key=lambda m: (overdue[m] - opening.cash[m], m))
    maker = ranking[-1]
    return (
        maker,
        ranking[0],
        [Bid(m, Decimal(1), Decimal(18), Decimal(0), Decimal(54)) for m in ranking[1:4]],
    )


def _path(result: Search, opening_funds: int) -> dict[str, int]:
    chosen = result.best
    if not chosen:
        # Keep the baseline's cash in aggregate totals when no orders are placed.
        zero = dict.fromkeys(
            (
                "completed",
                "next_ready",
                "next_buyer_gap",
                "next_start_gap",
                "volume",
                "sales",
                "advance",
                "drawn",
                "repaid",
                "fees",
                "margin",
                "avoided",
                "wear",
                "spent",
                "used",
                "returned",
                "bought",
            ),
            0,
        )
        return {**zero, "funds": opening_funds, "end_arrears": int(result.baseline[-1])}
    rows = chosen.periods
    return {
        "completed": 1,
        "next_ready": int(not chosen.next_buyer_gap and not chosen.next_start_gap),
        "next_buyer_gap": int(chosen.next_buyer_gap),
        "next_start_gap": int(chosen.next_start_gap),
        "volume": int(chosen.volume),
        "sales": int(chosen.sales),
        "advance": int(sum(p.advance for p in rows)),
        "drawn": int(sum(p.draw for p in rows)),
        "repaid": int(sum(p.repaid for p in rows)),
        "fees": int(chosen.financing_fees),
        "margin": int(chosen.margin),
        "avoided": int(chosen.avoided),
        "end_arrears": int(rows[-1].arrears),
        "funds": int(rows[-1].funds),
        "wear": int(rows[-1].cumulative_wear),
        "spent": int(rows[-1].cumulative_external),
        "used": int(sum(p.materials[0].used for p in rows)),
        "returned": int(sum(p.materials[0].returned for p in rows)),
        "bought": int(sum(p.materials[0].purchased for p in rows)),
    }


def compare_cycles(tape: list[list[Offer]]) -> dict[str, Any]:
    if len(tape) < 32:
        raise ValueError("Expected 32 weeks of contracts")
    future = portfolio(tape, 25).book + portfolio(tape, 29).book
    policies = {
        "own": _terms(0, 0),
        "advance": _terms(3000, 0),
        "advance_buffered": _terms(3000, 0, buffer=True),
        "broad": _terms(3000, 0),
        "broad_buffered": _terms(3000, 0, buffer=True),
        "reduced": _terms(3000, 0),
        "line": _terms(0, 12),
        "combined": _terms(2000, 12),
        "shortage": _terms(2000, 12, limit=3),
        "late": _terms(2000, 12, lead=25),
        "expensive": _terms(2000, 12, price=6),
    }
    summary: dict[str, Counter[str]] = {name: Counter() for name in policies}
    rejected: dict[str, Counter[str]] = {name: Counter() for name in policies}
    details: list[dict[str, Any]] = []
    for mode in ("relapse", "cashless"):
        for groups, opening, window, _ in recovery_cases(tape, mode):
            maker, lender, bids = _actors(opening)
            # Two controls isolate selection by free cash and willingness to repeat.
            pool = sorted(set(opening.cash) - {maker, lender})
            broad = [replace(b, buyer=pool[i * len(pool) // len(bids)]) for i, b in enumerate(bids)]
            reduced = [bids[0], *(replace(b, budget=Decimal(36)) for b in bids[1:])]
            alternatives = {"broad": broad, "broad_buffered": broad, "reduced": reduced}
            funds = int(sum(opening.cash.values()))
            paths = {}
            decisions = {}
            baseline = []
            for name, terms in policies.items():
                result = evaluate(
                    opening.unpaid + window.contracts + future,
                    alternatives.get(name, bids),
                    opening.cash,
                    window.start,
                    Market(maker, maker, Decimal(3), 1, 3, 6, 0),
                    terms,
                    lender if terms.line_limit else None,
                    {"A": 0},
                )
                baseline = [int(n) for n in result.baseline]
                paths[name] = _path(result, funds)
                decisions[name] = result.best.buyers if result.best else []
                summary[name].update(paths[name])
                rejected[name].update(result.blocked)
            details.append(
                {
                    "mode": mode,
                    "groups": groups,
                    "maker": maker,
                    "lender": lender,
                    "funds": funds,
                    "baseline": baseline,
                    "paths": paths,
                    "buyers": decisions,
                }
            )
    return {
        "model": "cycle-v1",
        "cases": len(details),
        "cycles": 3,
        "days": 84,
        "baseline": sum(case["baseline"][-1] for case in details),
        "summary": summary,
        "blocked": rejected,
        "details": details,
    }
