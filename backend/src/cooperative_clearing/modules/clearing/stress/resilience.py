"""Paired annual and two-year production scenarios, without minting new balances."""

from collections import Counter
from dataclasses import replace
from typing import Any

from cooperative_clearing.modules.clearing.stress.demand import recovery_cases
from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.reserve import portfolio
from cooperative_clearing.modules.clearing.stress.restart import paired_plans
from cooperative_clearing.modules.risk.domain.outlook import Forecast, Outlook, forecast


def _metrics(result: Forecast) -> dict[str, int]:
    last = result.periods[-1]
    return {
        "cases": 1,
        "running": result.running,
        "idle": sum(p.action == "idle" for p in result.periods),
        "repair": sum(p.action == "repair" for p in result.periods),
        "restarts": sum(p.action == "restart" for p in result.periods),
        "longest_pause": result.longest_pause,
        "last_quarter": int(all(p.sales for p in result.periods[-3:])),
        "last_active": int(bool(last.sales)),
        "ready": int(result.ready),
        "short": int(bool(last.shortage)),
        "mixed": int(any(len(v.ordered) > 1 for v in result.sources.values())),
        "peak_bps": max((v.peak_bps for v in result.sources.values()), default=0),
        "premium": int(sum(p.premium for p in result.periods)),
        "sales": int(result.sales),
        "lost_sales": int(result.lost_sales),
        "spent": int(result.spent),
        "deposited": int(result.deposited),
        "returned": int(result.returned),
        "refills": result.refills,
        "events": len(result.failures) + len(result.skipped),
        "failed": len(result.failures),
        "skipped": len(result.skipped),
        "exposed": int(result.exposed),
        "refunded": int(result.refunded),
        "refund_due": int(result.refund_due),
        "funds": int(sum(result.closing.values())),
        "external": int(result.external),
        "wear": int(result.wear),
        "old_arrears": int(last.old_arrears),
        "delayed": result.delayed,
        "end_" + (last.reason or last.action): 1,
        "next_" + result.readiness: 1,
    }


def _scenarios(people: list[str]) -> dict[str, Outlook]:
    a, b, c, d, e = people[:5]
    alternatives = [
        {
            "material": "A",
            "price": 2,
            "lead_days": 4,
            "stages": [
                {"member_id": c, "capacity": 9, "days": 2, "external": "0.3", "upstream_price": 1},
                {"member_id": d, "capacity": 9, "days": 2, "external": "0.3"},
            ],
        },
        {
            "material": "A",
            "price": 3,
            "lead_days": 2,
            "stages": [{"member_id": e, "capacity": 9, "days": 2, "external": 1}],
        },
    ]
    regular = [(1, 0), (6, 5000), (11, 0), (14, 5000), (18, 0), (23, 0)]
    clustered = [(1, 0), (2, 5000), (3, 0), (13, 0), (14, 5000), (15, 0)]
    configs = {}
    for months in (12, 24):
        for name in (
            "baseline",
            "single",
            "backup",
            "reserve",
            "diverse",
            "cluster",
            "slow",
            "small",
        ):
            fund = name in {"reserve", "diverse", "cluster", "slow", "small"}
            timeline = clustered if name == "cluster" else regular
            configs[f"{months}_{name}"] = Outlook.model_validate(
                {
                    "months": months,
                    "outage_days": 84,
                    "fund": {a: 25, b: 25} if fund else {},
                    "target": (12 if name == "small" else 24) if fund else 0,
                    "monthly": (4 if name == "slow" else 12) if fund else 0,
                    "limit": 24 if fund else 0,
                    "diversify": name in {"diverse", "cluster", "slow", "small"},
                    "premium_bps": 0,
                    "alternatives": [] if name in {"baseline", "single"} else alternatives,
                    "crises": [
                        {"month": n, "material": "A", "accepted_bps": share}
                        for n, share in timeline
                        if n <= months and name != "baseline"
                    ],
                }
            )
    return configs


def compare_resilience(tape: list[list[Offer]]) -> dict[str, Any]:
    if len(tape) < 32:
        raise ValueError("Expected 32 weeks of contracts")
    future = portfolio(tape, 25).book + portfolio(tape, 29).book
    details = []
    totals: dict[str, Counter[str]] = {}
    for mode in ("relapse", "cashless"):
        for groups, opening, window, _ in recovery_cases(tape, mode):
            contracts = opening.unpaid + window.contracts + future
            _, _, s, choice, _ = paired_plans(opening, contracts, window.start)
            outcomes = {}
            if choice:
                t = s.trial
                assert t.terms.stages
                remaining = t.opening.keys() - {
                    t.market.maker,
                    t.lender,
                    *t.terms.stages.pledges,
                    *(b.buyer for b in s.bids),
                }
                others = sorted(remaining, key=lambda k: (-t.opening[k], k))
                # Larger purchase authorizations do not increase cash on hand.
                s = replace(
                    s, bids=tuple(replace(b, budget=(b.goods + b.freight) * 25) for b in s.bids)
                )
                for name, config in _scenarios(others).items():
                    metrics = _metrics(forecast(s, choice, config, contracts))
                    outcomes[name] = metrics
                    totals.setdefault(name, Counter()).update(metrics)
            details.append(
                {
                    "mode": mode,
                    "groups": groups,
                    "buyers": choice.buyers if choice else [],
                    "order": int(choice.periods[0].goods) if choice else 0,
                    "opening": int(sum(opening.cash.values())),
                    "results": outcomes,
                }
            )
    return {
        "model": "resilience-v1",
        "cases": len(details),
        "paired": sum(bool(r["results"]) for r in details),
        "details": details,
        "summary": totals,
    }
