"""Paired stress paths on successive, disjoint contracts with one initial cash stock."""

import json
from dataclasses import asdict, replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.recovery import ADAPTIVE, REFILL
from cooperative_clearing.modules.clearing.stress.reserve import Portfolio, portfolio
from cooperative_clearing.modules.risk.domain.adaptive_reserve import (
    PortfolioPeak,
    portfolio_peak,
    reserve_target,
)
from cooperative_clearing.modules.risk.domain.distress import DistressReport, Window, project
from cooperative_clearing.modules.risk.domain.reserve import ZERO

RULES = replace(ADAPTIVE, horizon_days=27)


def _summarize(paths: list[DistressReport]) -> dict[str, int]:
    return {
        "during_recovery": sum(p.relapse_during_recovery for p in paths),
        "end_arrears": int(sum(p.final_arrears.total for p in paths)),
        "end_over_horizon": int(sum(p.final_arrears.over_horizon for p in paths)),
        "end_debtors": sum(len(p.final_arrears.members) for p in paths),
        "admitted": int(sum(w.new_due for p in paths for w in p.periods)),
        "deferred": int(sum(w.deferred for p in paths for w in p.periods)),
        "peak_arrears": int(max(w.arrears for p in paths for w in p.periods)),
        "longest_streak": max(p.longest_streak for p in paths),
        "paid": int(sum(w.paid for p in paths for w in p.periods)),
        "min_balance": int(min(w.closing for p in paths for w in p.periods)),
        "restoration_gap": int(sum(p.restoration_gap for p in paths)),
        "without_recovery": sum(p.periods_to_restore is None for p in paths),
        "full_fund_with_debt": sum(
            not p.restoration_gap and p.final_arrears.total > 0 for p in paths
        ),
    }


def _units(value: Decimal) -> int:
    if value != int(value):
        raise ArithmeticError("Expected whole synthetic units")
    return int(value)


def _detail(path: DistressReport) -> dict[str, Any]:
    data = asdict(path)
    data.pop("control", None)
    for row in data["periods"]:
        if row.get("workout") is None:
            row.pop("workout", None)
    return dict(json.loads(json.dumps(data, default=_units)))


def _outcomes(paths: list[DistressReport]) -> dict[str, int]:
    effects = [w.workout for path in paths for w in path.periods if w.workout]
    final = [path.periods[-1].workout for path in paths if path.periods[-1].workout]
    return {
        **_summarize(paths),
        "initial_debtors": sum(e.initial_debtors for e in final),
        "recovered": sum(e.recovered for e in final),
        "initial_remaining": int(sum(e.initial_remaining for e in final)),
        "redirected": int(sum(e.redirected for e in effects)),
        "matched": int(sum(e.matched for e in effects)),
        "received": int(sum(e.received for e in effects)),
        "end_postponed": int(sum(e.postponed - e.prepaid for e in final)),
    }


def paired_windows(
    tape: list[list[Offer]], workout: bool
) -> tuple[Portfolio, PortfolioPeak, Decimal, list[Window], set[tuple[str, ...]]]:
    # A four-week observation window, then five consecutive four-week books.
    training = portfolio(tape, 1)
    peak = portfolio_peak(training.book, training.active, training.groups)
    target = reserve_target(RULES, ZERO, ZERO, peak)[1]
    books = [portfolio(tape, i) for i in (5, 9, 13, 17, 21)]
    alternatives = (
        {o.key: o.alternative for batch in tape for o in batch if o.alternative} if workout else {}
    )
    dates = [min(p.deadline for p in b.book) for b in books]
    windows = [
        Window(start, start + timedelta(days=27), data.book, set(), alternatives)
        for start, data in zip(dates, books, strict=True)
    ]
    # Eight evenly spaced trading pairs, plus the largest gap on the observation book.
    choices = training.pairs
    clusters = {choices[k * len(choices) // 8] for k in range(8)} if choices else set()
    if peak.groups:
        clusters.add(tuple(peak.groups))
    if not clusters:
        clusters.add((min(training.groups.values()),))
    return training, peak, target, windows, clusters


def compare_distress(tape: list[list[Offer]], *, workout: bool = False) -> dict[str, Any]:
    training, peak, target, windows, clusters = paired_windows(tape, workout)
    next_stop = set(portfolio_peak(windows[3].contracts, training.active, training.groups).groups)

    def path(
        failed: set[str],
        duration: int,
        *,
        again: set[str] | None = None,
        refill: int = REFILL,
        cash: Decimal = target,
        pause: bool = False,
        cashless: bool = False,
        credit: int | None = None,
        periods: int = 0,
        demand: bool = False,
        timing_only: bool = False,
    ) -> DistressReport:
        schedule = [
            replace(
                w,
                stops=failed if i < duration else (again if i == 3 and again else set()),
                alternatives=None if timing_only else w.alternatives,
            )
            for i, w in enumerate(windows)
        ]
        return project(
            schedule,
            active=training.active,
            groups=training.groups,
            rules=RULES,
            target=target,
            balance=cash,
            holds={},
            spent={},
            covered={},
            paid_sources={},
            scale=0,
            refill=Decimal(refill),
            peak=peak,
            pause_credit=pause,
            cashless=cashless,
            credit_bps=credit,
            workout_periods=periods,
            counter_demand=demand,
        )

    cases = []
    for pair in sorted(clusters):
        failed = set(pair)

        if workout:
            cases.append(
                {
                    "relapse": path(failed, 2, again=failed, credit=10000),
                    "pause_credit": path(failed, 2, again=failed, credit=0),
                    "partial": path(failed, 2, again=failed, credit=5000),
                    "schedule": path(failed, 2, again=failed, periods=3),
                    "timing": path(failed, 2, again=failed, demand=True, timing_only=True),
                    "demand": path(failed, 2, again=failed, demand=True),
                    "cashless": path(failed, 2, again=failed, credit=10000, cashless=True),
                    "cashless_demand": path(failed, 2, again=failed, cashless=True, demand=True),
                    "combined": path(failed, 2, again=failed, periods=3, credit=5000),
                    "combined_demand": path(
                        failed, 2, again=failed, periods=3, credit=5000, demand=True
                    ),
                }
            )
            continue
        cases.append(
            {
                "uninterrupted": path(failed, 0),
                "single": path(failed, 1),
                "prolonged": path(failed, 2),
                "relapse": path(failed, 2, again=failed),
                "pause_credit": path(failed, 2, again=failed, pause=True),
                "cashless": path(failed, 2, again=failed, cashless=True),
                "adverse": path(failed, 2, again=next_stop or failed),
                "no_refill": path(failed, 2, again=failed, refill=0),
                "no_reserve": path(failed, 2, again=failed, refill=0, cash=ZERO),
            }
        )
        case = cases[-1]
        if any(
            case[mode].periods[:3] != case["prolonged"].periods[:3]
            for mode in ("relapse", "adverse")
        ):
            raise ArithmeticError("A later shock changed an earlier period")
    worst = max(cases, key=lambda c: c["relapse"].final_arrears.total)
    if workout:
        return {
            "model": "workout-v1",
            "cases": len(cases),
            "groups": sorted(clusters),
            "target": int(target),
            "floor": int(RULES.protected_floor),
            "refill": REFILL,
            "periods": 3,
            "partial_bps": 5000,
            "summary": {k: _outcomes([c[k] for c in cases]) for k in worst},
            "demand_comparison": {
                control: [
                    int(c[mode].final_arrears.total - c[control].final_arrears.total) for c in cases
                ]
                for control, mode in (
                    ("relapse", "demand"),
                    ("combined", "combined_demand"),
                    ("cashless", "cashless_demand"),
                    ("timing", "demand"),
                )
            },
            "worst_groups": sorted(clusters)[cases.index(worst)],
            "worst": {k: _detail(p) for k, p in worst.items()},
        }
    matched = [c for c in cases if c["relapse"].relapse_during_recovery]
    return {
        "model": "distress-v1",
        "cases": len(cases),
        "target": int(target),
        "floor": int(RULES.protected_floor),
        "refill": REFILL,
        "groups": sorted(clusters),
        "adverse_groups": sorted(next_stop),
        "summary": {k: _summarize([c[k] for c in cases]) for k in worst},
        "matched_recovery": {
            "cases": len(matched),
            "prolonged": int(sum(c["prolonged"].final_arrears.total for c in matched)),
            "relapse": int(sum(c["relapse"].final_arrears.total for c in matched)),
            "increased": sum(
                c["relapse"].final_arrears.total > c["prolonged"].final_arrears.total
                for c in matched
            ),
            "wave_4_prolonged": int(sum(c["prolonged"].periods[3].arrears for c in matched)),
            "wave_4_relapse": int(sum(c["relapse"].periods[3].arrears for c in matched)),
        },
        "worst_groups": sorted(clusters)[cases.index(worst)],
        "worst": {k: _detail(p) for k, p in worst.items()},
    }
