"""Matched walk-forward tests of the switch guard, line values and physical expansion."""

import argparse
import csv
from pathlib import Path
from random import Random

from forecast_selection_trials import compare_joint, experiment
from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, JointReport


def cases():
    step = [dict(start=9, months=8, lots=1)]
    outage = dict(start=17, months=3, lines=6)
    repeated = [dict(start=5 + i * 4, months=3, lots=i % 2, lines=8) for i in range(5)]
    partial = [dict(start=5, months=7, lots=1), dict(start=12, months=1, lots=3, lines=4)]
    for seed in (11, 19, 42, 76, 108, 305):
        def case(
            name, shocks=step, *, stable=None, fees=None, selection=None, wait=0,
            trial_seed=seed, **options,
        ):
            rules = {**(selection or {}), "stability": stable or {}}
            return name, experiment(trial_seed, shocks, fees or {}, options, rules, {}, wait)

        yield case("seasonal", [])
        yield case("recovery")
        yield case("surprise", stable={"outages": [outage]})
        yield case("partial", stable={"outages": [dict(outage, available=1)]}, wait=2)
        yield case("redirect", partial, stable={"outages": [dict(start=12, months=1, lines=4)]},
                   raw_cut_bps=0, income=32, routing={"neighbors": 8})
        yield case("scarce", stable={"outages": [outage]}, raw_cut_bps=9000, income=9, wait=3)
        yield case("no_rush", stable={"rush_limit": 0})
        yield case("one_slot", stable={"rush_limit": 1}, wait=1)
        yield case("alternating", repeated, selection={"switch_bps": 5}, wait=2)
        yield case("expensive", repeated, fees={"booking_bps": 200, "rush_bps": 1000})
        yield case("cheap_rush", fees={"booking_bps": 100, "rush_bps": 5},
                   stable={"outages": [outage]}, selection={"service_bps": 0})
        staggered = [
            dict(start=8 + 4 * i, months=1, first_line=1 + i, lines=6, available=i % 2)
            for i in range(5)
        ]
        yield case("staggered", repeated, stable={"outages": staggered}, wait=1)
        yield case("window_only", repeated, stable={"window_only": True, "outages": staggered})
        yield case("decade", [dict(start=9 + i * 10, months=5, lots=i % 3, lines=8 + i % 5)
                              for i in range(11)], months=120, stable={"outages": [
                                  dict(start=14 + i * 10, months=2, lines=6) for i in range(11)
                              ]}, selection={"lookback": 12}, wait=2)

    for seed in range(801, 825):
        rng = Random(seed)
        shocks = [dict(start=m, months=rng.randint(1, 5), lots=rng.randrange(4),
                       lines=rng.randint(3, 12)) for m in (4, 10, 16, 22, 28)]
        outages = [dict(start=s["start"] + s["months"], months=2, lines=s["lines"],
                        available=rng.randrange(2)) for s in shocks[::2]]
        yield "holdout", experiment(
            seed, shocks, {"rush_bps": rng.choice([50, 100, 500])},
            {"months": 36, "raw_cut_bps": rng.choice([2000, 4500, 7000]),
             "income": rng.choice([12, 15, 18])},
            {"stability": {"outages": outages}}, {}, seed % 4,
        )


def check(report):
    spec = report.experiment
    stress = report.forecast_stress
    audit = stress.selection
    policy = spec.demand.priority.forecast.revision
    stable = policy.selection.stability
    assert len(audit.timeline) == spec.months
    assert audit.switches == sum(c.switched for c in audit.timeline)
    if stable.window_only:
        assert stress.issued == audit.methods[0].result and not audit.switches
    assert all(not p.objections for p in report.trials if p.mode == report.recommended)
    for trial in report.trials[-4:]:
        if trial.mode.startswith("RESERVED"):
            assert trial.demand.priority.totals.displaced == 0
        cash = 12 * (spec.cash - spec.routing.initial * 4 + spec.wallet)
        stock = 12 * spec.routing.initial
        for row, choice in zip(trial.timeline, audit.timeline, strict=True):
            f, c, r = row.forecast, row.coordination, row.routing
            a = f.physical
            assert a.requested == f.shortfall == a.granted + a.denied
            assert a.denied == a.rerouted + a.unmet
            assert a.own + a.used == row.produced <= a.available
            assert a.granted + f.reserved == f.protected <= a.available - a.quota
            assert f.costs.rush * 10000 == a.granted * 10 * policy.rush_bps
            assert stock + row.delivered == row.produced + c.owned + row.stock
            stock = c.owned + row.stock
            assert cash + row.income == (row.cash + row.wallet + row.rebuilt + row.premium
                                         + 4 * (row.produced - c.used + c.bought)
                                         + r.paid + r.freight)
            cash = row.cash + row.wallet
            assert sum(spec.orders(row.month)) + row.demand.additional == (
                row.produced + row.buy_gap + row.finance_gap + row.material_gap + a.unmet
            )
            for line, actual in zip(choice.lines, f.lines, strict=True):
                assert actual.available == min(3, line.reserved + actual.flexible)
                assert actual.own + actual.used <= actual.available
                assert actual.used <= actual.quota
                assert actual.granted == min(actual.requested, actual.flexible)


def save_example(report: JointReport, label: str, out: Path):
    if report.experiment.seed == 42 and label in ("surprise", "redirect"):
        (out / f"{label}-42.json").write_bytes(TypeAdapter(JointReport).dump_json(report))


def sensitivity(out: Path):
    """Vary one stability parameter at a time on the same 24 additional calendars."""
    with (out / "sensitivity.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([
            "seed", "variant", "prior_slots", "min_wins", "switches", "issued", "window",
            "produced", "denied", "unmet", "recommended",
        ])
        for label, spec in cases():
            if label != "holdout":
                continue
            reference = None
            for name, changes in (
                ("default", {}), ("line_only", {"prior_slots": 0}),
                ("strong_prior", {"prior_slots": 12}), ("four_wins", {"min_wins": 4}),
            ):
                options = spec.model_dump()
                policy = options["demand"]["priority"]["forecast"]["revision"]["selection"]
                stable = policy["stability"]
                stable.update(changes)
                report = compare_joint(JointExperiment.model_validate(options))
                check(report)
                actual = report.forecast_stress.issued
                audit = report.forecast_stress.selection
                if reference is None:
                    reference = audit
                assert reference.manual == audit.manual
                if name == "four_wins":
                    assert audit.methods == reference.methods
                writer.writerow([
                    spec.seed, name, stable["prior_slots"], stable["min_wins"], audit.switches,
                    actual.value, audit.methods[0].result.value, actual.produced,
                    actual.physical.denied, actual.physical.unmet, report.recommended,
                ])
            print("Sensitivity", spec.seed, flush=True)


def run(out: Path):
    out.mkdir(exist_ok=True, parents=True)
    with (
        (out / "comparison.csv").open("w", newline="", encoding="utf-8") as stream,
        (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as summary,
        (out / "decisions.csv").open("w", newline="", encoding="utf-8") as log,
    ):
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([
            "scenario", "seed", "months", "switches", "unguarded_switches", "prevented",
            "fallbacks", "issued", "window", "unguarded", "pooled", "unrestricted", "manual",
            "requested", "granted", "denied", "rerouted", "unmet", "produced", "full_produced",
            "waiting", "lost", "booking", "rush", "recommended", "vetoes",
        ])
        ru = csv.writer(summary, delimiter=";", lineterminator="\n")
        ru.writerow([
            "Сценарий", "Номер", "Месяцев", "Смен без защиты", "Смен после проверки", "Возвратов",
            "Ценность выдач", "Эффект защиты", "Эффект отдельных оценок", "Эффект ограничения",
            "Эффект относительно окна при динамической брони", "Срочных мест предоставлено",
            "Отказано", "Приняты соседями", "Без замены за месяц", "Выпуск", "Выбор",
        ])
        history = csv.writer(log, lineterminator="\n")
        history.writerow([
            "scenario", "seed", "month", "method", "reason", "wins", "lead", "without_best",
            "early", "late", "hurdle", "low_value", "high_value", "reserved", "denied",
            "rerouted", "unmet",
        ])
        for label, spec in cases():
            report = compare_joint(spec)
            check(report)
            save_example(report, label, out)
            stress = report.forecast_stress
            audit, actual = stress.selection, stress.issued
            s, a = audit.stability, actual.physical
            window = audit.methods[0].result
            writer.writerow([
                label, spec.seed, spec.months, audit.switches, s.unguarded_switches, s.prevented,
                s.fallbacks, actual.value, window.value, s.unguarded.value, s.pooled.value,
                s.unrestricted.value, audit.manual.value, a.requested, a.granted, a.denied,
                a.rerouted, a.unmet, actual.produced, s.unrestricted.produced, actual.waiting,
                actual.lost, actual.costs.booking, actual.costs.rush, report.recommended,
                " ".join(report.trials[-1].objections),
            ])
            ru.writerow([
                label, spec.seed, spec.months, s.unguarded_switches, audit.switches, s.fallbacks,
                actual.value, actual.value - s.unguarded.value, actual.value - s.pooled.value,
                actual.value - s.unrestricted.value, actual.value - window.value, a.granted,
                a.denied, a.rerouted, a.unmet, actual.produced, report.recommended,
            ])
            for row, c in zip(report.trials[-1].timeline, audit.timeline, strict=True):
                values = [line.estimate.unit_value for line in c.lines]
                p = row.forecast.physical
                history.writerow([
                    label, spec.seed, row.month, c.method, c.review.reason, c.review.wins,
                    c.review.lead, c.review.without_best, c.review.early_lead, c.review.late_lead,
                    c.review.hurdle, min(values), max(values),
                    row.forecast.reserved, p.denied, p.rerouted, p.unmet,
                ])
            print(label, spec.seed, a.denied, a.rerouted, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sensitivity", action="store_true", help="Check paired parameters only")
    args = parser.parse_args()
    if args.sensitivity:
        args.out.mkdir(exist_ok=True, parents=True)
        sensitivity(args.out)
    else:
        run(args.out)
