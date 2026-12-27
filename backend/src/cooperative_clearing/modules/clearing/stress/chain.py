"""Matched local supply, buyer liquidity and shocks to selected prepaid groups."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from cooperative_clearing.modules.clearing.stress.cycle import _actors, _path, _terms
from cooperative_clearing.modules.clearing.stress.demand import recovery_cases
from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.reserve import portfolio
from cooperative_clearing.modules.risk.domain.chain import Chain
from cooperative_clearing.modules.risk.domain.cycle import Bid, Market, Search, evaluate
from cooperative_clearing.modules.risk.domain.interruption import Shock, disrupt


def _local(bids: list[Bid], labour: bool) -> Chain:
    # The same three members can earn income even if the selected sales
    # basket contains fewer than three of their bids.
    return Chain.model_validate(
        {
            "wages": {bids[0].buyer: 2} if labour else {},
            "sources": {
                "A": [
                    {
                        "member_id": bids[1].buyer,
                        "days": 2,
                        "capacity": 9,
                        "external": "0.3",
                        "upstream_price": 1,
                    },
                    {"member_id": bids[2].buyer, "days": 2, "capacity": 9, "external": "0.3"},
                ]
            },
        }
    )


def _failures(search: Search) -> dict[str, dict[str, int]]:
    choice = search.best
    if not choice:
        return {}
    reports = {}
    for code in (None, "A"):
        for period in (1, 2, 3):
            fault = disrupt(search, choice, Shock(period=period, material=code))
            if not fault:
                continue
            last = fault.periods[-1]
            label = "goods" if not code else "supply"
            reports[f"{label}_{period}"] = {
                "cases": 1,
                "sales": int(fault.sales),
                "lost_sales": int(fault.lost_sales),
                "spent": int(fault.external),
                "wear": int(fault.wear),
                "funds": int(last.funds),
                "prepaid": int(fault.prepaid),
                "refunded": int(fault.refunded),
                "stock_gap": int(fault.shortage.get("A", Decimal(0))),
                "replacement_cost": int(fault.replacement_cost),
                "refund_due": int(fault.refund_due),
                "loan_due": int(fault.loan_due),
                "old_arrears": int(last.old_arrears),
                "normal_arrears": int(choice.periods[-1].arrears),
                "delayed": fault.delayed,
                "with_delays": int(bool(fault.delayed)),
                "with_unpaid": int(bool(fault.refund_due or fault.loan_due)),
                "buyer_gap": int(last.buyer_gap),
            }
    return reports


def _protected(search: Search, member: str) -> Decimal:
    """Minimum initial cash to reproduce the old calendar, plus a fixed free balance."""
    changes: dict[date, Decimal] = defaultdict(Decimal)
    for rows in search.trial.calendar:
        for p in rows:
            if member not in (p.payer, p.recipient):
                continue
            for day, amount in search.trial.reference.flows.get(p.key, []):
                if p.payer == member:
                    changes[day] -= amount
                else:
                    changes[day + timedelta(days=1)] += amount
    balance = minimum = Decimal(0)
    for day in sorted(changes):
        balance += changes[day]
        minimum = min(minimum, balance)
    return min(search.trial.opening[member], Decimal(42) - minimum)


def compare_chains(tape: list[list[Offer]]) -> dict[str, Any]:
    if len(tape) < 32:
        raise ValueError("Expected 32 weeks of contracts")
    future = portfolio(tape, 25).book + portfolio(tape, 29).book
    details = []
    totals: dict[str, dict[str, Counter[str]]] = {}
    shocks: dict[str, dict[str, dict[str, Counter[str]]]] = {}
    for mode in ("relapse", "cashless"):
        for groups, opening, window, _ in recovery_cases(tape, mode):
            maker, lender, bids = _actors(opening)
            linked = _local(bids, True)
            alternatives = {
                "external": _terms(3000, 0),
                "materials": _terms(3000, 0).model_copy(update={"chain": _local(bids, False)}),
                "local": _terms(3000, 0).model_copy(update={"chain": linked}),
                "financed": _terms(2000, 12).model_copy(update={"chain": linked}),
            }
            protected = opening.cash.copy()
            for regime in ("original", "tight", "protected"):
                cash = opening.cash.copy()
                if regime == "tight":
                    for b in bids:
                        cash[b.buyer] = min(cash[b.buyer], Decimal(42))
                if regime == "protected":
                    cash = protected
                funds = int(sum(cash.values()))
                paths: dict[str, dict[str, Any]] = {}
                summary = totals.setdefault(regime, {})
                disrupted = shocks.setdefault(regime, {})
                baseline = 0
                for name, terms in alternatives.items():
                    result = evaluate(
                        opening.unpaid + window.contracts + future,
                        bids,
                        cash,
                        window.start,
                        Market(maker, maker, Decimal(3), 1, 3, 6, 0),
                        terms,
                        lender if terms.line_limit else None,
                        {"A": 0},
                    )
                    if regime == "original" and name == "external":
                        for b in bids:
                            protected[b.buyer] = _protected(result, b.buyer)
                    baseline = int(result.baseline[-1])
                    metrics = _path(result, funds)
                    records = (
                        [p.local for p in result.best.periods if p.local] if result.best else []
                    )
                    metrics["retained"] = int(sum(r.retained for r in records))
                    metrics["earned_by_buyers"] = int(
                        sum(p.income for r in records for p in r.buyers)
                    )
                    failures = _failures(result) if name in {"local", "financed"} else {}
                    summary.setdefault(name, Counter()).update(metrics)
                    for tag, shock in failures.items():
                        disrupted.setdefault(name, {}).setdefault(tag, Counter()).update(shock)
                    paths[name] = {
                        **metrics,
                        "buyers": result.best.buyers if result.best else [],
                        "shocks": failures,
                        "blocked": result.blocked,
                    }
                details.append(
                    {
                        "groups": groups,
                        "mode": mode,
                        "regime": regime,
                        "opening": funds,
                        "baseline": baseline,
                        "paths": paths,
                    }
                )
    return {
        "model": "chain-v1",
        "cases": len(details),
        "summary": totals,
        "shocks": shocks,
        "details": details,
    }
