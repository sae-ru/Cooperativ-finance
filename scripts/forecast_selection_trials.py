"""Walk-forward trials of capacity choices against matched stage 28 plans."""

import argparse
import csv
import random
from collections import Counter
from pathlib import Path

from forecast_error_trials import scenarios, verify
from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import (
    PRICE,
    JointExperiment,
    JointReport,
    compare_joint,
)
from cooperative_clearing.modules.risk.domain.forecast_selection import METHODS


def cases():
    for scenario, shocks, fees, options in scenarios():
        yield scenario, shocks, fees, options, {}, {}
    step = [{"start": 9, "months": 8, "lots": 1}]
    yield "full_cover", step, {}, {}, {"service_bps": 10000}, {}
    yield "no_floor", step, {}, {}, {"service_bps": 0}, {}
    yield "cheap_rush", step, {"booking_bps": 100, "rush_bps": 5}, {}, {"service_bps": 0}, {}
    yield "inertia", step, {}, {}, {"switch_bps": 500}, {}
    yield "volatile", [
        {"start": 5 + 2 * i, "months": 1, "lots": i % 2, "lines": 6 + i % 7}
        for i in range(10)
    ], {}, {}, {"lookback": 4, "min_history": 2}, {}
    yield "entry", [dict(step[0], lines=5)], {}, {}, {}, {
        "first_months": [1, 2, 3, 4, 5, 8, 9, 12, 13, 18, 24, 25],
        "urgent_by_buyer": [0, 1, 2, 3] * 3,
    }
    yield "decade", [
        {"start": 9 + 10 * i, "months": 5, "lots": i % 3, "lines": 8 + i % 5}
        for i in range(11)
    ], {}, {"months": 120}, {"lookback": 12, "coverage_bps": 9000}, {}


def check(report):
    verify(report)
    stress = report.forecast_stress
    audit = stress.selection
    order = report.experiment.demand.priority
    fee = order.forecast.revision
    rule = fee.selection
    issued = report.trials[-1]
    assert len(audit.timeline) == len(issued.timeline)
    assert all(m.result.costs.rush >= 0 for m in audit.methods)
    assert [m.method for m in audit.methods] == list(METHODS)
    previous = "WINDOW"
    measured, covered, sufficient, width = 0, 0, 0, 0
    for k, choice in enumerate([*audit.timeline, audit.next_month]):
        scores = {s.method: s.value for s in choice.scores}
        assert list(scores) == list(METHODS)
        months = min(rule.lookback, max(0, k + 1 - min(order.start(i) for i in range(12))))
        assert choice.months == months
        winner = max(scores, key=scores.get)
        gain = scores[winner] - scores[previous]
        change = months >= rule.min_history and gain * 10000 > PRICE * months * rule.switch_bps
        assert choice.switched == change and choice.method == (winner if change else previous)
        previous = choice.method
        if k:
            assert issued.timeline[k - 1].forecast.outlook[0] == sum(
                line.predicted for line in choice.lines
            )
        if k == len(audit.timeline):
            break
        f = issued.timeline[k].forecast
        assert f.reserved == sum(line.reserved for line in choice.lines)
        assert f.predicted == sum(line.predicted for line in choice.lines)
        for i, actual in enumerate(report.experiment.orders(k + 1)):
            line = choice.lines[i]
            assert line.samples == min(rule.lookback, max(0, k + 1 - order.start(i)))
            if k + 1 < order.start(i):
                assert line.predicted == line.reserved == 0
                continue
            if k + 1 == order.start(i):
                assert line.predicted == line.reserved == 3
            bins = line.weights
            assert len(bins) == 4 and 0 <= line.lower <= line.upper <= 3
            assert sum(bins[: line.reserved + 1]) * 10000 >= rule.service_bps * sum(bins)
            assert sum(bins[line.lower : line.upper + 1]) * 10000 >= rule.coverage_bps * sum(bins)
            measured += 1
            covered += int(line.lower <= actual <= line.upper)
            sufficient += int(line.reserved >= actual)
            width += line.upper - line.lower
    assert (measured, covered, sufficient, width) == (
        audit.evaluated, audit.covered, audit.sufficient, audit.width
    )
    assert audit.switches == sum(c.switched for c in audit.timeline)
    d = issued.demand.priority
    assert issued.audit and issued.audit.breaches == 0
    assert stress.issued.value == (
        4 * issued.produced - issued.audit.freight - issued.audit.storage
        - d.totals.wait_loss - stress.issued.costs.total
    )


def experiment(seed, shocks, fees, options, selection, priority, wait=0):
    return JointExperiment.model_validate({
        "seed": seed, "months": 24, "cash": 160, "income": 18, "raw_cut_bps": 3000,
        **options,
        "demand": {
            "quiet_every": 4, "wait_months": wait, "recovery_months": 3,
            "shocks": shocks or None,
            "priority": {
                **priority,
                "forecast": {"revision": {**fees, "selection": selection}},
            },
        },
    })


def sensitivity(out):
    """Reserve separate seeds and calendars for checking the cost of frequent switches."""
    with (out / "sensitivity.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([
            "seed", "switch_bps", "switches", "value", "manual", "window", "produced",
            "waiting", "shortfall", "cost", "covered", "sufficient", "evaluated", "recommended",
        ])
        for seed in range(701, 749):
            rng = random.Random(seed)
            shocks = [
                {"start": start, "months": rng.randint(1, 5),
                 "lots": rng.randrange(4), "lines": rng.randint(3, 12)}
                for start in (4, 10, 16, 22, 28)
            ]
            options = {"months": 36, "raw_cut_bps": rng.choice((2000, 4500, 7000)),
                       "income": rng.choice((12, 15, 18))}
            fees = {"rush_bps": rng.choice((50, 100, 500))}
            previous = None
            for threshold in (5, 100):
                spec = experiment(seed, shocks, fees, options, {"switch_bps": threshold}, {}, seed % 4)
                report = compare_joint(spec)
                check(report)
                stress = report.forecast_stress
                s, p = stress.selection, stress.issued
                if previous:
                    assert s.methods == previous.methods and s.manual == previous.manual
                previous = s
                writer.writerow([
                    seed, threshold, s.switches, p.value, s.manual.value, s.methods[0].result.value,
                    p.produced, p.waiting, p.shortfall, p.costs.total, s.covered,
                    s.sufficient, s.evaluated, report.recommended,
                ])
            if seed % 8 == 4:
                print("Sensitivity through", seed, flush=True)


def main(out: Path, switch_bps: int | None = None) -> None:
    out.mkdir(exist_ok=True, parents=True)
    codec = TypeAdapter(JointReport)
    with (
        (out / "comparison.csv").open("w", newline="", encoding="utf-8") as stream,
        (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as summary,
        (out / "decisions.csv").open("w", newline="", encoding="utf-8") as log,
    ):
        comparison = csv.writer(stream, lineterminator="\n")
        comparison.writerow([
            "scenario", "seed", "months", "plan", "error", "reserved", "shortfall", "idle",
            "total", "produced", "additional", "waiting", "lost", "value", "vs_manual",
            "evaluated", "covered", "width", "sufficient", "switches", *METHODS, "recommended",
        ])
        compact = csv.writer(summary, delimiter=";", lineterminator="\n")
        compact.writerow([
            "Сценарий", "Номер", "Месяцев", "Смен стратегии", "Окно", "С пересмотром",
            "Последний месяц", "Активных наблюдений", "В интервале", "Сумма ширин",
            "Хватило брони", "Срочных мест", "Бронь", "Выпуск до", "Выпуск после",
            "Затраты до", "Затраты после", "Изменение ценности к пересмотру",
            "Изменение ценности к прежнему окну", "Эффект динамической брони",
            "Эффект переключений", "Порог смены, б. п.", "Выбор",
        ])
        history = csv.writer(log, lineterminator="\n")
        history.writerow([
            "scenario", "seed", "month", "past", "chosen", "switched", *METHODS,
            "predicted", "reserved", "actual", "shortfall", "cost", "spare_slots", "spare_value",
        ])
        for label, shocks, fees, options, selection, priority in cases():
            if switch_bps is not None:
                selection = {"switch_bps": switch_bps, **selection}
            for seed in (38, 42, 43, 301, 304, 309):
                spec = experiment(seed, shocks, fees, options, selection, priority)
                report = compare_joint(spec)
                check(report)
                stress = report.forecast_stress
                audit = stress.selection
                manual, issued = audit.manual, stress.issued
                counts = Counter(c.method for c in audit.timeline)
                use = [counts[m] for m in METHODS]
                measured = [audit.evaluated, audit.covered, audit.width, audit.sufficient]
                arrivals = report.trials[-1].demand.totals.arrivals
                plans = {
                    "static": stress.static, "manual": manual,
                    **{m.method: m.result for m in audit.methods},
                    "auto": issued, "exact": stress.exact,
                }
                for name, p in plans.items():
                    metrics = [*measured, audit.switches, *use] if name == "auto" else [""] * 8
                    comparison.writerow([
                        label, seed, spec.months, name, p.error, arrivals + p.costs.idle - p.shortfall,
                        p.shortfall, p.costs.idle, p.costs.total, p.produced, p.additional,
                        p.waiting, p.lost, p.value, p.value - manual.value, *metrics, report.recommended,
                    ])
                amounts = [
                    manual.costs.total, issued.costs.total, issued.value - manual.value,
                    issued.value - stress.static.value,
                    plans["WINDOW"].value - stress.static.value,
                    issued.value - plans["WINDOW"].value,
                ]
                assert amounts[-1] + amounts[-2] == amounts[-3]
                compact.writerow([
                    label, seed, spec.months, audit.switches, *use, *measured, issued.shortfall,
                    report.trials[-1].forecast.reserved, manual.produced, issued.produced,
                    *(str(x).replace(".", ",") for x in amounts),
                    spec.demand.priority.forecast.revision.selection.switch_bps, report.recommended,
                ])
                for c, row in zip(audit.timeline, report.trials[-1].timeline, strict=True):
                    f = row.forecast
                    history.writerow([
                        label, seed, row.month, c.months, c.method, int(c.switched),
                        *(s.value for s in c.scores), f.predicted, f.reserved, row.demand.arrivals,
                        f.shortfall, f.costs.total, c.spare.slots, c.spare.value,
                    ])
                if seed == 42 and label in ("step", "expensive", "entry"):
                    (out / f"{label}-{seed}.json").write_bytes(codec.dump_json(report, indent=2) + b"\n")
            print(label, "verified", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--main-only", action="store_true", help="Skip the extra 48 calendars")
    parser.add_argument("--switch-bps", type=int, help="Override the default in the main series")
    args = parser.parse_args()
    main(args.out, args.switch_bps)
    if not args.main_only:
        sensitivity(args.out)
