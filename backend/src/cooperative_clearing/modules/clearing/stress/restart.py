"""Pair the same buyers on identical calendars under alternative settlement policies."""

from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Any

from cooperative_clearing.modules.clearing.domain.arrears import Settlement
from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.clearing.stress.chain import _local
from cooperative_clearing.modules.clearing.stress.cycle import _actors, _terms
from cooperative_clearing.modules.clearing.stress.demand import recovery_cases
from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.reserve import portfolio
from cooperative_clearing.modules.risk.domain.cycle import (
    Market,
    Programme,
    Search,
    Stages,
    evaluate,
)
from cooperative_clearing.modules.risk.domain.interruption import Shock
from cooperative_clearing.modules.risk.domain.restart import Recovery, respond


def _run(
    search: Search,
    choice: Programme,
    percent: int,
    code: str | None = None,
    days: int = 2,
    period: int = 1,
    immediate: bool = False,
) -> dict[str, int]:
    r = respond(
        search,
        choice,
        Shock(period=period, material=code),
        Recovery(
            accepted_bps=percent * 100,
            resume=True,
            repair_days=days,
            repair_cost=0,
            immediate_cover=immediate,
        ),
    )
    last = r.periods[-1]
    return {
        "cases": 1,
        **({"end_" + last.reason: 1} if last.reason else {"end_" + last.action: 1}),
        "wear_gap": int(r.wear_gap),
        "loan_paid": int(r.loan_paid),
        "buyer_gap": int(last.buyer_gap),
        "repair_gap": int(last.repair_gap),
        "start_gap": int(last.start_gap),
        "normal_arrears": int(choice.periods[-1].arrears),
        "sales": int(r.sales),
        "lost_sales": int(r.lost_sales),
        "stopped_sales": int(r.stopped_sales),
        "extra_sales": int(r.sales - r.stopped_sales),
        "restarted": int(bool(r.restarted)),
        "unlocked": int(sum(o.unlocked for o in r.orders)),
        "held": int(sum(o.held for o in r.orders)),
        "exposed": int(r.exposed),
        "covered": int(r.covered),
        "refunded": int(r.refunded),
        "refund_due": int(r.refund_due),
        "loan_due": int(r.loan_due),
        "stock_gap": int(last.shortage.get("A", 0)),
        "repair_spent": int(r.repair_spent),
        "old_arrears": int(last.old_arrears),
        "stopped_arrears": int(r.stopped_arrears),
        "delayed": r.delayed,
        "funds": int(last.funds),
        "external": int(r.external),
        "wear": int(r.wear),
        "peak_draw": int(choice.peak_draw),
        "fees": int(choice.financing_fees),
    }


def paired_plans(
    opening: Settlement, contracts: list[Payment], start: date
) -> tuple[Search, Search, Search, Programme | None, str]:
    maker, lender, bids = _actors(opening)
    candidates = opening.cash.keys() - {maker, lender, *(b.buyer for b in bids)}
    a, b, other = sorted(candidates, key=lambda k: (-opening.cash[k], k))[:3]
    stages = Stages.model_validate(
        {"start_bps": 2500, "work_bps": 2500, "cover_bps": 5000, "pledges": {a: 2, b: 3}}
    )
    terms = _terms(3000, 12).model_copy(update={"chain": _local(bids, True)})
    market = Market(maker, maker, Decimal(3), 1, 3, 6, 0, 2)
    no_cover = stages.model_copy(update={"cover_bps": 0, "pledges": {}})
    base, held, protected = (
        evaluate(contracts, bids, opening.cash, start, market, policy, lender, {"A": 0})
        for policy in (
            terms,
            terms.model_copy(update={"stages": no_cover}),
            terms.model_copy(update={"stages": stages}),
        )
    )
    original = {tuple(c.buyers): c for c in base.eligible}
    held_choices = {tuple(c.buyers): c for c in held.eligible}
    common = original.keys() & held_choices.keys()
    chosen = next((c for c in protected.eligible if tuple(c.buyers) in common), None)
    return base, held, protected, chosen, other


def compare_restarts(tape: list[list[Offer]]) -> dict[str, Any]:
    if len(tape) < 32:
        raise ValueError("Expected 32 weeks of contracts")
    future = portfolio(tape, 25).book + portfolio(tape, 29).book
    details = []
    totals: dict[str, Counter[str]] = {}
    liquid_totals: dict[str, Counter[str]] = {}
    for mode in ("relapse", "cashless"):
        for groups, opening, window, _ in recovery_cases(tape, mode):
            maker, lender, bids = _actors(opening)
            contracts = opening.unpaid + window.contracts + future
            base, held, protected, chosen, other = paired_plans(opening, contracts, window.start)
            original = {tuple(c.buyers): c for c in base.eligible}
            held_choices = {tuple(c.buyers): c for c in held.eligible}
            results = {}
            liquid = {}
            if chosen:
                upfront = original[tuple(chosen.buyers)]
                results = {
                    "shared_0": _run(protected, chosen, 0, immediate=True),
                    "shared_supply": _run(protected, chosen, 0, "A", immediate=True),
                    "upfront_0": _run(base, upfront, 0),
                    "held_0": _run(held, held_choices[tuple(chosen.buyers)], 0),
                    "goods_0": _run(protected, chosen, 0),
                    "goods_50": _run(protected, chosen, 50),
                    "goods_75": _run(protected, chosen, 75),
                    "goods_75_slow": _run(protected, chosen, 75, days=35),
                    "goods_75_second": _run(protected, chosen, 75, period=2),
                    "upfront_supply": _run(base, upfront, 0, "A"),
                    "held_supply": _run(held, held_choices[tuple(chosen.buyers)], 0, "A"),
                    "supply_90": _run(protected, chosen, 90, "A"),
                    "supply_0": _run(protected, chosen, 0, "A"),
                    "supply_50": _run(protected, chosen, 50, "A"),
                    "supply_50_slow": _run(protected, chosen, 50, "A", days=35),
                }
                for key, metrics in results.items():
                    totals.setdefault(key, Counter()).update(metrics)
                # Independent counterfactual from day one. Swap only the
                # producer role, keeping cash, contracts, contributors and buyers.
                if opening.cash[other] > opening.cash[maker]:
                    alternate = evaluate(
                        contracts,
                        bids,
                        opening.cash,
                        window.start,
                        Market(other, other, Decimal(3), 1, 3, 6, 0, 2),
                        protected.trial.terms,
                        lender,
                        {"A": 0},
                    )
                    same = next((c for c in alternate.eligible if c.buyers == chosen.buyers), None)
                    if same:
                        liquid = {
                            "goods_0": _run(alternate, same, 0),
                            "supply_0": _run(alternate, same, 0, "A"),
                            "supply_50": _run(alternate, same, 50, "A"),
                            "supply_50_slow": _run(alternate, same, 50, "A", days=35),
                        }
                        for key, metrics in liquid.items():
                            liquid_totals.setdefault(key, Counter()).update(metrics)
            details.append(
                {
                    "groups": groups,
                    "mode": mode,
                    "opening": int(sum(opening.cash.values())),
                    "original": bool(base.best),
                    "held_only": bool(held.best),
                    "staged": bool(protected.best),
                    "blocked": protected.blocked,
                    "planned": int(chosen.sales) if chosen else 0,
                    "buyers": chosen.buyers if chosen else [],
                    "results": results,
                    "liquid": liquid,
                    "maker_cash": int(opening.cash[maker]),
                    "liquid_cash": int(opening.cash[other]),
                }
            )
    return {
        "model": "restart-v1",
        "cases": len(details),
        "original": sum(d["original"] for d in details),
        "held_only": sum(d["held_only"] for d in details),
        "staged": sum(d["staged"] for d in details),
        "paired": sum(bool(d["results"]) for d in details),
        "summary": totals,
        "liquid_pairs": sum(bool(d["liquid"]) for d in details),
        "liquid_summary": liquid_totals,
        "details": details,
    }
