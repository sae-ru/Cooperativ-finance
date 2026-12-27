"""Compare restocking failures on the same eligible groups as the staged recovery tests."""

from collections import Counter
from typing import Any

from cooperative_clearing.modules.clearing.stress.demand import recovery_cases
from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.reserve import portfolio
from cooperative_clearing.modules.clearing.stress.restart import paired_plans
from cooperative_clearing.modules.risk.domain.cycle import Programme, Search
from cooperative_clearing.modules.risk.domain.interruption import Shock
from cooperative_clearing.modules.risk.domain.restart import Recovery, respond


def _run(
    search: Search,
    choice: Programme,
    *,
    fund: bool = True,
    alternate: bool = True,
    offline: int = 84,
    limit: int = 24,
    repeats: tuple[tuple[int, int], ...] = (),
) -> dict[str, int]:
    t = search.trial
    assert t.terms.stages
    others = t.opening.keys() - {
        t.market.maker,
        t.lender,
        *t.terms.stages.pledges,
        *(b.buyer for b in search.bids),
    }
    a, b, c, d, e = sorted(others, key=lambda k: (-t.opening[k], k))[:5]
    options = [
        {
            "material": "A",
            "price": 2,
            "lead_days": 4,
            "stages": [
                {"member_id": c, "days": 2, "capacity": 9, "external": "0.3", "upstream_price": 1},
                {"member_id": d, "days": 2, "capacity": 9, "external": "0.3"},
            ],
        },
        {
            "material": "A",
            "price": 3,
            "lead_days": 2,
            "stages": [{"member_id": e, "days": 2, "capacity": 9, "external": 1}],
        },
    ]
    policy = Recovery.model_validate(
        {
            "accepted_bps": 0,
            "resume": True,
            "repair_days": 2,
            "repair_cost": 0,
            "continuity": {
                "outage_days": offline,
                "fund": {a: 25, b: 25} if fund else {},
                "limit": limit if fund else 0,
                "alternatives": options if alternate else [],
                "repeats": [
                    {"period": n, "material": "A", "accepted_bps": ratio} for n, ratio in repeats
                ],
            },
        }
    )
    r = respond(search, choice, Shock(period=1, material="A"), policy)
    s = r.continuity
    assert s
    last = r.periods[-1]
    return {
        "cases": 1,
        "locked": int(sum(s.locked.values())),
        "spent": int(s.spent),
        "returned": int(s.remaining),
        "failed": len(s.failures),
        "skipped": len(s.skipped),
        "changes": sum(len(w.switched) for w in s.windows),
        "stock_gap": int(last.shortage.get("A", 0)),
        "repair_spent": int(r.repair_spent),
        "restarted": int(bool(r.restarted)),
        "ready": int(s.readiness == "ready"),
        "stock_restored": int(not last.shortage),
        "restarted_ready": int(bool(r.restarted) and s.readiness == "ready"),
        "status_" + s.readiness: 1,
        "sales": int(r.sales),
        "lost_sales": int(r.lost_sales),
        "extra_sales": int(r.sales - r.stopped_sales),
        "old_arrears": int(last.old_arrears),
        "stopped_arrears": int(r.stopped_arrears),
        "delayed": r.delayed,
        "funds": int(last.funds),
        "external": int(r.external),
        "wear": int(r.wear),
        "exposed": int(r.exposed),
        "covered": int(r.covered),
        "refunded": int(r.refunded),
        "refund_due": int(r.refund_due),
        "loan_due": int(r.loan_due),
        "end_" + (last.reason or last.action): 1,
    }


def compare_continuity(tape: list[list[Offer]]) -> dict[str, Any]:
    if len(tape) < 32:
        raise ValueError("Expected 32 weeks of contracts")
    future = portfolio(tape, 25).book + portfolio(tape, 29).book
    totals: dict[str, Counter[str]] = {}
    details = []
    for mode in ("relapse", "cashless"):
        for groups, opening, window, _ in recovery_cases(tape, mode):
            _, _, s, choice, _ = paired_plans(
                opening, opening.unpaid + window.contracts + future, window.start
            )
            results = {}
            if choice:
                results = {
                    "original": _run(s, choice, offline=0, fund=False, alternate=False),
                    "outage": _run(s, choice, fund=False, alternate=False),
                    "fund_recovered": _run(s, choice, offline=2, alternate=False),
                    "fund_only": _run(s, choice, alternate=False),
                    "alternate_only": _run(s, choice, fund=False),
                    "limited": _run(s, choice, limit=8),
                    "both": _run(s, choice),
                    "repair_failed": _run(s, choice, repeats=((2, 0),)),
                    "repair_partial": _run(s, choice, repeats=((2, 5000),)),
                    "refill_failed": _run(s, choice, repeats=((3, 0),)),
                    "double": _run(s, choice, repeats=((2, 5000), (3, 0))),
                }
                for scenario, metrics in results.items():
                    totals.setdefault(scenario, Counter()).update(metrics)
            details.append(
                {
                    "mode": mode,
                    "groups": groups,
                    "opening": int(sum(opening.cash.values())),
                    "buyers": choice.buyers if choice else [],
                    "planned": int(choice.sales) if choice else 0,
                    "results": results,
                }
            )
    return {
        "model": "continuity-v1",
        "cases": len(details),
        "paired": sum(bool(d["results"]) for d in details),
        "summary": totals,
        "details": details,
    }
