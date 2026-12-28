"""Matched trials of prearranged orders, common incidents and cash-financed expansion."""

import argparse
import csv
from decimal import Decimal
from pathlib import Path
from random import Random

from forecast_selection_trials import compare_joint, experiment
from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import JointReport


def cases():
    area = dict(start=12, months=3, lines=4, remaining=0)
    warning = [area]
    shifted = [dict(start=5, months=7, lots=1), dict(start=12, months=1, lots=3, lines=4)]
    peak = [dict(start=9, months=8, lots=1)]

    def trial(
        label, seed, *, events=warning, signals=warning, budget=1, prices=None,
        demand=shifted, wait=0, stable=None, **params,
    ):
        options = dict(raw_cut_bps=0, income=32, cash=240, routing={"neighbors": 8})
        settings = dict(incidents=events, warnings=signals, rush_budget=budget)
        selection = {"stability": {"contingency": settings, **(stable or {})}}
        return label, experiment(seed, demand, prices or {}, options | params, selection, {}, wait)

    for seed in (11, 19, 42, 76):
        yield trial("normal", seed, events=None, signals=None)
        yield trial("announced", seed)
        yield trial("surprise", seed, signals=None)
        yield trial("false_alarm", seed, events=None)
        yield trial("donors_hit", seed, events=[dict(area, lines=6)])
        yield trial("blackout", seed, events=[dict(area, lines=12)])
        yield trial("partial", seed, events=[dict(area, remaining=1)], wait=1)
        yield trial("no_links", seed, routing={"neighbors": 0})
        yield trial("short_cash", seed, cash=50, income=12, raw_cut_bps=7500, wait=2)
        yield trial("unfunded", seed, budget=0)
        yield trial("expensive", seed, prices={"rush_bps": 1500}, demand=peak)
        yield trial("higher_budget", seed, prices={"rush_bps": 1500}, demand=peak, budget=5)
        yield trial("overlap", seed, events=[area, dict(start=13, months=3, first_line=3,
                  lines=7, remaining=1)], stable={"outages": [dict(start=11, months=6)]}, wait=1)
        series = [dict(start=8 + i * 10, months=3, first_line=1 + i % 6, lines=5,
                       remaining=i % 2) for i in range(12)]
        yield trial("repeated", seed, months=120, events=series, signals=series[::2], wait=2,
                    demand=[dict(start=5 + 10*i, months=4, lots=i % 3) for i in range(12)],
                    income=18, raw_cut_bps=5000, cash=160)


def sensitivity_cases():
    """Combine noisy signals with unannounced failures on separate calendars."""
    def event(rng: Random):
        first = rng.randint(1, 12)
        return dict(
            start=rng.randint(1, 12), months=rng.randint(1, 11), first_line=first,
            lines=rng.randint(1, 13 - first), remaining=rng.randrange(3),
        )

    for seed in range(901, 933):
        rng = Random(seed)
        signals = [event(rng) for _ in range(4)]
        actual = [event(rng) for _ in range(4)] + signals[:2]
        options = dict(
            cash=rng.randint(45, 220), income=rng.randint(6, 30), raw_cut_bps=rng.randrange(9000),
            routing={"neighbors": rng.randint(0, 11)},
        )
        demand = [
            dict(start=m, months=rng.randint(1, 4), lots=rng.randrange(4), lines=rng.randint(1, 12))
            for m in (1, 6, 11, 16, 20)
        ]
        policy = dict(
            incidents=actual, warnings=signals, rush_budget=rng.randrange(5),
            remember=bool(seed % 3),
        )
        rule = {"stability": {"rush_limit": rng.randrange(4), "contingency": policy}}
        prices = {"rush_bps": rng.choice([0, 1, 5, 513, 1000, 2000])}
        yield "sensitivity", experiment(seed, demand, prices, options, rule, {}, rng.randint(0, 3))


def check(report):
    spec = report.experiment
    contingency = spec.contingency
    stress = report.forecast_stress
    assert len(report.trials) == 18 and stress.contingency
    assert not next(p for p in report.trials if p.mode == report.recommended).objections
    assert not stress.contingency.reactive.emergency.standby
    assert not stress.contingency.intact.emergency.broken
    assert not stress.contingency.external.emergency.unfunded
    assert not stress.contingency.zero_budget.emergency.paid
    for trial in report.trials:
        cash = 12 * (spec.cash - 4 * spec.routing.initial + spec.wallet)
        stock = 12 * spec.routing.initial
        credits = [Decimal(0)] * 12
        if trial.mode.startswith("RESERVED"):
            assert trial.demand.priority.totals.displaced == 0
        for row in trial.timeline:
            d, c, r = row.demand, row.coordination, row.routing
            assert 0 <= row.produced <= sum(contingency.limits(row.month))
            assert min(row.buy_gap, row.finance_gap, row.material_gap, row.capacity_gap) >= 0
            assert d.arrivals + d.additional == (
                row.produced + row.buy_gap + row.finance_gap + row.material_gap + row.capacity_gap
            )
            if not row.incident:
                continue
            f, a = row.forecast, row.incident.totals
            assert a.installed == sum(contingency.limits(row.month))
            assert a.made == a.received == sum(m.delivered for m in row.incident.routes)
            assert a.made <= a.standby - a.standby_lost
            assert a.standby == sum(m.planned for m in row.incident.routes)
            assert a.paid == f.costs.rush
            assert f.protected == f.reserved - a.broken + a.granted
            assert f.physical.unmet == row.capacity_gap
            assert f.physical.denied == a.physical_denied + a.unfunded
            assert f.physical.denied == f.physical.rerouted + row.capacity_gap
            assert row.produced == f.physical.own + f.used
            assert row.stock + c.owned + row.produced == stock + row.delivered
            stock = row.stock + c.owned
            accounts = row.incident.economics
            booking = 0
            if accounts:
                b = accounts.totals
                pool = accounts.funding.pool if accounts.funding else None
                paid = pool.spent if pool else 0
                assert b.buyer.fee + b.maker.fee + paid == f.costs.booking
                booking = b.buyer.draw + b.maker.draw - b.cash_back
                if pool:
                    booking += pool.deposited
            assert cash + row.income == (
                row.cash + row.wallet + row.premium + row.rebuilt + r.paid + r.freight
                + 4 * (row.produced - c.used + c.bought) + a.cash_draw + booking
            )
            cash = row.cash + row.wallet
            for i, (x, p) in enumerate(zip(row.incident.lines, f.lines, strict=True)):
                assert p.own + p.used <= p.available <= x.installed
                assert p.used <= p.quota <= spec.demand.priority.forecast.max_extra
                assert x.made <= p.used and x.received <= p.rerouted
                assert p.requested == x.granted + x.physical_denied + x.unfunded
                assert x.paid <= contingency.rush_budget
                if accounts:
                    bill = accounts.lines[i]
                    assert 0 <= x.credit < contingency.economics.advance_units
                    assert credits[i] + x.cash_draw + bill.rush_change == (
                        x.credit + x.paid + bill.refunded
                    )
                else:
                    assert 0 <= x.credit < 1 and credits[i] + x.cash_draw == x.credit + x.paid
                credits[i] = x.credit
        if trial.forecast:
            e = trial.forecast.emergency
            if trial.forecast.economics:
                b = trial.forecast.economics.totals
                assert e.paid + e.credit + b.refunded == e.cash_draw + b.rush_change
            else:
                assert e.paid + e.credit == e.cash_draw
            assert trial.produced == sum(row.produced for row in trial.timeline)
            assert trial.demand.priority.value == (
                4 * trial.produced - trial.audit.freight - trial.audit.storage
                - trial.demand.priority.totals.wait_loss - trial.forecast.costs.total
            )


def run(out: Path, *, sensitivity: bool = False):
    if sensitivity:
        out = out / "sensitivity"
    out.mkdir(parents=True, exist_ok=True)
    with (
        (out / "comparison.csv").open("w", encoding="utf-8", newline="") as stream,
        (out / "comparison-ru.csv").open("w", encoding="utf-8-sig", newline="") as compact,
        (out / "routes.csv").open("w", encoding="utf-8", newline="") as details,
    ):
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([
            "scenario", "seed", "months", "broken", "planned", "backup_lost", "made",
            "standby_cost", "physical_denied", "unfunded", "granted", "paid", "draw", "credit",
            "rerouted", "unmet", "produced", "reactive_produced", "zero_produced",
            "external_produced", "intact_produced",
            "value", "reactive", "zero_budget", "external", "intact", "waiting", "lost",
            "arrears", "uncovered", "recommended", "vetoes",
        ])
        ru = csv.writer(compact, delimiter=";", lineterminator="\n")
        ru.writerow([
            "Сценарий", "Номер", "Месяцев", "Потеряно мест брони", "План переноса",
            "Сорвано запасных мест", "Перенесено заранее", "Отказ оборудования", "Нет средств",
            "Выделено денег", "Оплачено", "Остаток аванса", "Выпуск", "Эффект переноса по выпуску",
            "Эффект переноса по ценности", "Эффект финансирования по выпуску",
            "Эффект аварий по выпуску", "Выбор",
        ])
        history = csv.writer(details, lineterminator="\n")
        history.writerow([
            "scenario", "seed", "month", "buyer", "maker", "planned", "delivered", "status"
        ])
        for label, spec in (sensitivity_cases() if sensitivity else cases()):
            print(label, spec.seed, flush=True)
            report = compare_joint(spec)
            check(report)
            path = report.trials[-1]
            actual = report.forecast_stress.issued
            c = report.forecast_stress.contingency
            e = actual.emergency
            if spec.seed == 42 and label in ("announced", "blackout"):
                (out / f"{label}-42.json").write_bytes(TypeAdapter(JointReport).dump_json(report))
            writer.writerow([
                label, spec.seed, spec.months, e.broken, e.standby, e.standby_lost, e.made,
                e.standby_cost, e.physical_denied, e.unfunded, e.granted, e.paid, e.cash_draw,
                e.credit, actual.physical.rerouted, actual.physical.unmet,
                actual.produced, c.reactive.produced, c.zero_budget.produced, c.external.produced,
                c.intact.produced, actual.value, c.reactive.value, c.zero_budget.value,
                c.external.value, c.intact.value, actual.waiting, actual.lost, path.arrears,
                path.uncovered, report.recommended, " ".join(path.objections),
            ])
            ru.writerow([
                label, spec.seed, spec.months, e.broken, e.standby, e.standby_lost, e.made,
                e.physical_denied, e.unfunded, e.cash_draw, e.paid, e.credit, actual.produced,
                actual.produced - c.reactive.produced, actual.value - c.reactive.value,
                actual.produced - c.zero_budget.produced, actual.produced - c.intact.produced,
                report.recommended,
            ])
            for row in path.timeline:
                for order in row.incident.routes:
                    history.writerow([label, spec.seed, row.month, order.buyer, order.maker,
                                      order.planned, order.delivered, order.status])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sensitivity", action="store_true", help="Run 32 mixed calendars")
    args = parser.parse_args()
    run(args.out, sensitivity=args.sensitivity)
