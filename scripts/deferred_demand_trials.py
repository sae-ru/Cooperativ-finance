"""Replay matched orders and reconcile deliveries, expirations, money and stock."""

import csv
import sys
from decimal import Decimal
from pathlib import Path

from gain_sharing_trials import verify
from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
)


def scenarios():
    for months in (12, 24, 60, 120):
        yield str(months), {"months": months}, {}, {}
    seasonal = {"quiet_every": 4}
    retry = {**seasonal, "wait_months": 0, "recovery_months": 3}
    yield "seasonal", {}, seasonal, {}
    yield "no_retry", {}, {**retry, "recovery_months": 0}, {}
    yield "retry", {}, retry, {}
    yield "long_wait", {}, {**seasonal, "wait_months": 6}, {}
    yield "mixed", {}, {**seasonal, "buyer_waits": [0, 1, 2] * 4, "recovery_months": 3}, {}
    yield "no_links", {}, retry, {"neighbors": 0}
    yield "no_cost", {}, {**retry, "reserve_cost_bps": 0}, {}
    yield "high_cost", {}, {**retry, "reserve_cost_bps": 2000}, {}
    yield "reserve_6", {}, retry, {"sharing": {"reserve_lots": 6}}
    yield "scarce", {"income": 9, "raw_cut_bps": 9500, "demand_cut_bps": 8000}, retry, {}


def check(spec, path, base):
    verify(spec, path)
    pending = retry = opening = exposure = paid = 0
    q = spec.demand
    a = path.demand.totals
    assert len(path.demand.buyers) == 12
    for m in path.timeline:
        t = m.demand
        assert t.arrivals == sum(spec.orders(m.month))
        assert pending + t.arrivals == t.immediate + t.delayed + t.expired + t.pending
        assert retry + t.expired == t.recovered + t.lost + t.recoverable
        assert m.produced == t.immediate + t.delayed + t.recovered
        assert t.deferred == t.arrivals - t.immediate
        assert 0 <= t.recovered <= min(retry, t.additional)
        assert t.frozen == opening and t.waiting == pending
        assert t.cost == Decimal(opening * q.reserve_cost_bps) / 10000
        assert not t.additional or path.mode.startswith(("RECOVERY", "GUARDED", "RESERVED"))
        exposure += opening
        paid += m.produced
        pending, retry = t.pending, t.recoverable
        opening = m.routing.sharing.balance if m.routing.sharing else 0
    assert a.arrivals == paid + pending + retry + a.lost
    assert a.expired == a.lost + retry + a.recovered
    assert a.frozen == exposure and a.cost == Decimal(exposure * q.reserve_cost_bps) / 10000
    assert a.cost + path.demand.net_margin == path.audit.sharing.margin
    for field in (
        "arrivals",
        "lost",
        "pending",
        "recoverable",
        "immediate",
        "delayed",
        "recovered",
        "wait_sum",
        "waiting",
        "additional",
        "expired",
        "deferred",
    ):
        assert sum(getattr(b, field) for b in path.demand.buyers) == getattr(a, field)
    for i, b in enumerate(path.demand.buyers):
        wait = q.buyer_waits[i] if q.buyer_waits else q.wait_months
        assert b.max_wait <= wait + q.recovery_months
        assert (
            b.arrivals == b.immediate + b.delayed + b.recovered + b.pending + b.recoverable + b.lost
        )
    ref = base.demand.totals
    reasons = set(path.objections)
    assert ("COST" in reasons) == (a.cost > 0 and path.demand.net_margin <= 0)
    assert ("WAIT" in reasons) == (a.waiting > ref.waiting)
    assert ("LOST" in reasons) == (a.lost + retry > ref.lost + ref.recoverable)


def main(out: Path):
    out.mkdir(exist_ok=True, parents=True)
    codec = TypeAdapter(JointReport)
    counts = [
        "arrivals",
        "immediate",
        "deferred",
        "delayed",
        "expired",
        "recovered",
        "lost",
        "pending",
        "recoverable",
        "additional",
        "wait_sum",
        "max_wait",
        "waiting",
        "frozen",
        "cost",
    ]
    money = ["produced", "buy_gap", "arrears", "uncovered", "premium"]
    reference = {}
    with (
        (out / "trials.csv").open("w", newline="") as log,
        (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as pairs,
    ):
        detail = csv.writer(log, lineterminator="\n")
        summary = csv.writer(pairs, lineterminator="\n", delimiter=";")
        detail.writerow(
            [
                "scenario",
                "seed",
                "months",
                "mode",
                "recommended",
                "objections",
                *money,
                "breaches",
                "unfinished",
                "margin",
                *counts,
                "net_margin",
            ]
        )
        summary.writerow(
            [
                "Сценарий",
                "Календарь",
                "Месяцев",
                "Новые партии",
                "Выпуск без возврата",
                "Выпуск после возврата",
                "Изменение выпуска",
                "Исполнено из очереди",
                "Возвращено после отказа",
                "Потеряно окончательно",
                "Ещё ожидают",
                "Возможен возврат",
                "Максимальное ожидание",
                "Сумма начальных остатков",
                "Стоимость резерва",
                "Маржа после оценки",
                "Причины отклонения",
                "Выбор",
            ]
        )
        for label, params, demand, routing in scenarios():
            for seed in [*range(38, 47), *range(201, 210)]:
                spec = JointExperiment.model_validate(
                    {"seed": seed, **params, "demand": demand, "routing": routing}
                )
                report = compare_joint(spec)
                assert len(report.trials) == 10 and len({t.loss for t in report.trials}) == 1
                for i, t in enumerate(report.trials):
                    check(spec, t, report.trials[i % 2])
                    a = t.demand.totals
                    detail.writerow(
                        [
                            label,
                            seed,
                            spec.months,
                            t.mode,
                            report.recommended,
                            ",".join(t.objections),
                            *(getattr(t, k) for k in money),
                            t.audit.breaches,
                            t.audit.unfinished,
                            t.audit.sharing.margin,
                            *(getattr(a, k) for k in counts),
                            t.demand.net_margin,
                        ]
                    )
                    if t.mode == report.recommended:
                        assert not t.objections and not t.audit.breaches
                    if label == "retry":
                        reference[seed, i] = t.timeline
                    if label in ("no_cost", "high_cost"):
                        for m, r in zip(t.timeline, reference[seed, i], strict=True):
                            assert (m.cash, m.wallet, m.premium, m.produced, m.routing) == (
                                r.cash,
                                r.wallet,
                                r.premium,
                                r.produced,
                                r.routing,
                            )
                old, new = report.trials[-3::2]
                if label in {"no_retry", "no_links"}:
                    assert old.timeline == new.timeline
                a = new.demand.totals
                summary.writerow(
                    [
                        label,
                        seed,
                        spec.months,
                        a.arrivals,
                        old.produced,
                        new.produced,
                        new.produced - old.produced,
                        a.delayed,
                        a.recovered,
                        a.lost,
                        a.pending,
                        a.recoverable,
                        a.max_wait,
                        a.frozen,
                        str(a.cost).replace(".", ","),
                        str(new.demand.net_margin).replace(".", ","),
                        ", ".join(new.objections),
                        report.recommended,
                    ]
                )
                if (label, seed) in {("60", 42), ("retry", 42), ("seasonal", 42), ("mixed", 201)}:
                    (out / f"{label}-{seed}.json").write_bytes(
                        codec.dump_json(report, indent=2) + b"\n"
                    )
            print(label, "verified", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
