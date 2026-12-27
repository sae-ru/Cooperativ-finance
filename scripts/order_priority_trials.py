"""Compare retrieval rules on a common arrival calendar and shock tape."""

import csv
import sys
from dataclasses import asdict
from pathlib import Path

from deferred_demand_trials import check
from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
)
from cooperative_clearing.modules.risk.domain.order_priority import total


def scenarios():
    for months in (12, 60, 120):
        yield str(months), {"months": months}, {}, {}, {}
    seasonal = {"quiet_every": 4, "recovery_months": 3}
    retry = {**seasonal, "wait_months": 0}
    entrants = {"first_months": [1] * 9 + [3, 5, 9]}
    yield "retry", {}, retry, {}, {}
    yield "entry", {}, retry, entrants, {}
    yield (
        "mixed",
        {},
        {**seasonal, "buyer_waits": [0, 1, 2] * 4},
        {**entrants, "urgent_by_buyer": [0, 1, 2] * 4},
        {},
    )
    yield "regular", {}, seasonal, {}, {}
    yield "no_floor", {}, seasonal, {"urgent_lots": 0, "new_bps": 0}, {}
    yield "full_floor", {}, seasonal, {"new_bps": 10000}, {}
    yield "no_decay", {}, seasonal, {"wait_cost_bps": 0}, {}
    yield "high_decay", {}, seasonal, {"wait_cost_bps": 3000}, {}
    yield "zero_after_one", {}, seasonal, {"wait_cost_bps": 10000}, {}
    yield "no_links", {}, retry, {}, {"neighbors": 0}
    yield "scarce", {"income": 9, "raw_cut_bps": 9500, "demand_cut_bps": 8000}, retry, entrants, {}


def reconcile(spec, path, base, peer):
    check(spec, path, base)
    d = path.demand.totals
    v = path.demand.priority
    x = v.totals
    assert v.reference == peer.mode and v.difference == v.value - peer.demand.priority.value
    assert len(v.buyers) == 12
    assert total(v.buyers) == total([m.demand.priority for m in path.timeline]) == x
    assert x.immediate == d.immediate
    assert x.late_value + x.wait_loss == 10 * (d.delayed + d.recovered)
    assert min(x.late_value, x.wait_loss) >= 0
    assert (
        v.value
        == 4 * path.produced - path.audit.freight - path.audit.storage - d.cost - x.wait_loss
    )
    for i, b in enumerate(v.buyers):
        assert (
            b.urgent_filled <= b.protected_filled <= b.immediate == path.demand.buyers[i].immediate
        )
        assert b.urgent <= b.protected <= path.demand.buyers[i].arrivals
        assert b.first_filled <= b.first <= b.protected
        assert b.urgent_displaced <= b.displaced and b.first_displaced <= b.displaced
        assert path.demand.buyers[i].lost >= b.urgent - b.urgent_filled
        assert b.displaced >= max(0, peer.demand.priority.buyers[i].immediate - b.immediate)
    for reason, reject in {
        "DISPLACED": x.displaced,
        "URGENT": x.urgent_displaced,
        "ENTRY": x.first_displaced,
        "BASELINE": x.local_shortfall,
        "VALUE": v.difference < 0,
    }.items():
        assert (reason in path.objections) == bool(reject)


def main(out):
    out.mkdir(exist_ok=True, parents=True)
    codec = TypeAdapter(JointReport)
    with (
        (out / "trials.csv").open("w", newline="") as log,
        (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as pairs,
    ):
        detail = None
        summary = csv.writer(pairs, lineterminator="\n", delimiter=";")
        summary.writerow(
            [
                "Сценарий",
                "Календарь",
                "Месяцев",
                "Стратегия",
                "Сравнение",
                "Выпущено",
                "Сразу",
                "Срочных выдано",
                "Срочных всего",
                "При первом обращении выдано",
                "При первом обращении всего",
                "Возвращено",
                "Вытеснено новых",
                "Из них срочных",
                "Из них при первом обращении",
                "Потери к исходному плану",
                "Снижение ценности",
                "Ценность поздних выдач",
                "Результат",
                "Разница",
                "Причины отклонения",
                "Выбор",
            ]
        )
        for label, params, demand, priority, routing in scenarios():
            for seed in [*range(38, 47), *range(301, 310)]:
                spec = JointExperiment.model_validate(
                    {
                        "seed": seed,
                        **params,
                        "demand": {**demand, "priority": priority},
                        "routing": routing,
                    }
                )
                report = compare_joint(spec)
                paths = {p.mode: p for p in report.trials}
                assert len(paths) == 14 and len({t.loss for t in report.trials}) == 1
                selected = paths[report.recommended]
                assert not selected.objections and not selected.audit.breaches
                for t in report.trials:
                    mode = t.mode.removesuffix("_CONTROL")
                    suffix = t.mode[len(mode) :]
                    peer = {"RECOVERY": "BALANCED", "GUARDED": "PRIORITY"}.get(mode, "LOCAL")
                    reconcile(spec, t, paths["LOCAL" + suffix], paths[peer + suffix])
                    d = t.demand.totals
                    v = t.demand.priority
                    x = v.totals
                    row = dict(
                        scenario=label,
                        seed=seed,
                        months=spec.months,
                        mode=t.mode,
                        reference=v.reference,
                        recommended=report.recommended,
                        objections=",".join(t.objections),
                        produced=t.produced,
                        arrears=t.arrears,
                        uncovered=t.uncovered,
                        unfinished=t.audit.unfinished,
                        breaches=t.audit.breaches,
                        **{k: v for k, v in asdict(d).items() if k != "priority"},
                        value=v.value,
                        difference=v.difference,
                    )
                    row.update(asdict(x))
                    if detail is None:
                        detail = csv.DictWriter(log, fieldnames=list(row), lineterminator="\n")
                        detail.writeheader()
                    detail.writerow(row)
                    if t.mode in ("GUARDED", "RECOVERY"):
                        summary.writerow(
                            [
                                label,
                                seed,
                                spec.months,
                                t.mode,
                                v.reference,
                                t.produced,
                                x.immediate,
                                x.urgent_filled,
                                x.urgent,
                                x.first_filled,
                                x.first,
                                d.recovered,
                                x.displaced,
                                x.urgent_displaced,
                                x.first_displaced,
                                x.local_shortfall,
                                *[
                                    str(a).replace(".", ",")
                                    for a in (x.wait_loss, x.late_value, v.value, v.difference)
                                ],
                                ", ".join(t.objections),
                                report.recommended,
                            ]
                        )
                if (label, seed) in {("60", 42), ("retry", 42), ("entry", 42), ("mixed", 301)}:
                    (out / f"{label}-{seed}.json").write_bytes(
                        codec.dump_json(report, indent=2) + b"\n"
                    )
            print(label, "verified", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
