"""Matched recovery baskets after four crisis periods. No fund top-up in the test window."""

from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from typing import Any

from cooperative_clearing.modules.clearing.domain.arrears import Settlement
from cooperative_clearing.modules.clearing.stress.distress import RULES, paired_windows
from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.recovery import REFILL
from cooperative_clearing.modules.risk.domain.demand import (
    MAX_ORDERS,
    DemandOutcome,
    Switch,
    optimize,
)
from cooperative_clearing.modules.risk.domain.distress import Window, project

# Each generated alternate is one equal-price, same-category production batch.
# This is spare capacity after the original book, never an inferred live limit.
LOSS_BPS = 2500


def _basket(window: Window, opening: Settlement) -> list[Switch]:
    reverse: Counter[tuple[str, str]] = Counter()
    for p in opening.unpaid:
        reverse[p.payer, p.recipient] += int(p.amount)
    # Deliberately include competition for capacity. Rank only by debt known at entry;
    # take the first two deliveries for each pair, never look at simulated outcomes.
    candidates = []
    for p in window.contracts:
        maker = (window.alternatives or {}).get(p.key)
        if maker and maker != p.recipient and (maker, p.payer) in reverse:
            candidates.append(Switch(p, maker, Decimal(1), (maker,)))
    options = []
    taken: Counter[str] = Counter()
    for s in sorted(
        candidates,
        key=lambda s: (-reverse[s.maker, s.order.payer], s.maker, s.order.deadline, s.order.key),
    ):
        if taken[s.maker] < 2:
            options.append(s)
            taken[s.maker] += 1
            if len(options) == MAX_ORDERS:
                break
    return options


def _metrics(o: DemandOutcome, limits: dict[str, Decimal]) -> Counter[str]:
    return Counter(
        arrears=int(o.arrears),
        repaid=int(o.repaid),
        shifted=int(o.shifted),
        switched=len(o.chosen),
        lost=int(sum(o.lost.values())),
        new_debtors=o.new_debtors,
        delayed_payments=o.delayed_payments,
        overloaded=sum(n > limits[k] for k, n in o.used.items()),
        changed=int(bool(o.chosen)),
        transferred=int(bool(o.shifted)),
    )


def recovery_cases(
    tape: list[list[Offer]], mode: str
) -> Iterator[tuple[tuple[str, ...], Settlement, Window, list[Switch]]]:
    training, peak, target, windows, clusters = paired_windows(tape, True)
    recovery = windows[-1]
    for pair in sorted(clusters):
        ledger: list[Settlement] = []
        project(
            [
                replace(w, stops=set(pair) if i in (0, 1, 3) else set())
                for i, w in enumerate(windows[:-1])
            ],
            active=training.active,
            groups=training.groups,
            rules=RULES,
            target=target,
            balance=target,
            holds={},
            spent={},
            covered={},
            paid_sources={},
            scale=0,
            refill=Decimal(REFILL),
            peak=peak,
            cashless=mode == "cashless",
            on_close=ledger.append,
        )
        opening = ledger[0]
        options = _basket(recovery, opening)
        yield pair, opening, recovery, options


def compare_demand(
    tape: list[list[Offer]], *, spare_batches: int = 1, max_loss_bps: int = LOSS_BPS
) -> dict[str, Any]:
    """Hold the crisis path and candidate set fixed when varying laboratory assumptions."""
    if not isinstance(spare_batches, int) or spare_batches < 0:
        raise ValueError("Expected a nonnegative batch count")
    report: dict[str, Any] = {
        "model": "demand-v1",
        "selection": "two_per_maker",
        "max_loss_bps": max_loss_bps,
        "spare_batches": spare_batches,
        "limit": MAX_ORDERS,
    }
    for mode in ("relapse", "cashless"):
        totals: dict[str, Counter[str]] = {}
        results = []
        for pair, opening, recovery, options in recovery_cases(tape, mode):
            limits = dict.fromkeys((s.maker for s in options), Decimal(spare_batches))
            keys = {s.order.key for s in options}
            fixed = opening.unpaid + [p for p in recovery.contracts if p.key not in keys]
            trial = optimize(
                fixed,
                options,
                limits,
                opening.cash,
                recovery.start,
                recovery.end,
                max_loss_bps=max_loss_bps,
            )
            detail = {}
            for name, outcome in (
                ("baseline", trial.baseline),
                ("unconstrained", trial.unconstrained),
                ("capacity_only", trial.capacity_only),
                ("protected", trial.best),
            ):
                metrics = _metrics(outcome, limits)
                totals.setdefault(name, Counter()).update(metrics)
                detail[name] = {**metrics, "orders": outcome.chosen}
            results.append(
                {
                    "groups": pair,
                    "options": len(options),
                    "checked": trial.checked,
                    "blocked_capacity": trial.over_capacity,
                    "blocked_risk": trial.unsafe,
                    "closing_cash": int(sum(opening.cash.values())),
                    "paths": detail,
                }
            )
        report["cases"] = len(results)
        report[mode] = totals
        report[mode + "_cases"] = results
    return report
