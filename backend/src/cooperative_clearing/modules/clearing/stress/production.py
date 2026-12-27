"""Re-evaluate day-28 decisions through days 56 and 84 on the same synthetic ledger."""

from collections import Counter
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from cooperative_clearing.modules.clearing.stress.demand import LOSS_BPS, recovery_cases
from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.reserve import portfolio
from cooperative_clearing.modules.risk.domain.demand import DemandOutcome, Switch, optimize
from cooperative_clearing.modules.risk.domain.production import (
    Job,
    Material,
    ProductionPlan,
    RecipePair,
    Shift,
)


def _plan(start: date, options: list[Switch]) -> ProductionPlan:
    # Inputs and setup minutes compete across products, regardless of supplier.
    n = len(options)
    base = Job(day=1, machine="M", minutes=Decimal(1), parts={"A": Decimal(1)})
    return ProductionPlan(
        start=start,
        materials=[
            Material(
                code="A", unit="pack", stock=Decimal(n + 5), booked=Decimal(2), price=Decimal(8)
            )
        ],
        machines=[Shift(code="M", day=1, minutes=n + 5, booked=2, rate=Decimal(0))],
        jobs={
            s.order.key: RecipePair(
                original=base,
                alternative=Job(
                    machine="M",
                    day=1,
                    minutes=Decimal(3 - i % 2),
                    parts={"A": Decimal(2 + i % 2)},
                    fixed=Decimal(2 if i % 3 == 2 else 0),
                ),
            )
            for i, s in enumerate(options)
        },
    )


def _path(outcome: DemandOutcome) -> dict[str, Any]:
    plan = outcome.production
    assert plan
    return {
        "orders": outcome.chosen,
        "cost": int(plan.total_cost),
        "outlay": int(plan.outlay),
        "margin": int(plan.margin),
        "periods": [
            {k: v.isoformat() if isinstance(v, date) else int(v) for k, v in asdict(p).items()}
            for p in plan.periods
        ],
    }


def compare_production(tape: list[list[Offer]]) -> dict[str, Any]:
    if len(tape) < 32:
        raise ValueError("Expected 32 weeks of production and payment scenarios")
    future = portfolio(tape, 25).book + portfolio(tape, 29).book
    blocked: Counter[str] = Counter()
    cases = []
    skipped = 0
    for mode in ("relapse", "cashless"):
        for groups, opening, window, options in recovery_cases(tape, mode):
            if not options:
                skipped += 1
                continue
            keys = {s.order.key for s in options}
            contracts = opening.unpaid + [p for p in window.contracts if p.key not in keys] + future
            limits = dict.fromkeys((s.maker for s in options), Decimal(1))
            search = optimize(
                contracts,
                options,
                limits,
                opening.cash,
                window.start,
                window.start + timedelta(days=83),
                max_loss_bps=LOSS_BPS,
                production=_plan(window.start, options),
                scale=0,
            )
            assert search.first_window
            blocked.update(search.blocked)
            cases.append(
                {
                    "mode": mode,
                    "groups": groups,
                    "cash": int(sum(opening.cash.values())),
                    "checked": search.checked,
                    "over_capacity": search.over_capacity,
                    "unsafe": search.unsafe,
                    "blocked": search.blocked,
                    "paths": {
                        "baseline": _path(search.baseline),
                        "first_window": _path(search.first_window),
                        "protected": _path(search.best),
                    },
                }
            )
    return {
        "model": "production-v1",
        "horizon_days": 84,
        "max_loss_bps": LOSS_BPS,
        "skipped_no_orders": skipped,
        "blocked": dict(blocked),
        "cases": cases,
    }
