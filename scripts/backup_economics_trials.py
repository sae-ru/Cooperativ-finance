"""Matched shared-infrastructure failures, supplier quotes and individual fee accounts."""

import argparse
import csv
from decimal import Decimal
from pathlib import Path

from production_incident_trials import check, compare_joint, experiment
from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import JointReport
from cooperative_clearing.modules.risk.domain.booking_accounts import Allocation


def cases():
    demand = [dict(start=5, months=7, lots=1), dict(start=12, months=1, lots=3, lines=4)]
    warning = [dict(start=12, months=3, lines=4)]
    grid = dict(lines=[1, 2, 3, 4, 5, 6], risk_bps=10000)
    depot = dict(lines=[2, 4, 7, 9, 11], risk_bps=8500)
    event = dict(group=1, start=12, months=3)
    quotes = [40] * 6 + [750, 900, 30, 80, 100, 300]

    def trial(
        seed, label, *, groups=None, faults=None, alerts=None, signals=warning,
        prices=None, orders=demand, wait=0, stable=None, economy=None, **params,
    ):
        options = dict(raw_cut_bps=0, income=32, cash=240, routing={"neighbors": 8})
        fees = dict(booking_bps=40, rush_bps=500) | (prices or {})
        policy = dict(
            groups=groups or [grid], incidents=[event] if faults is None else faults or None,
            warnings=alerts, advance_units=3, buyer_bps=4000,
        ) | (economy or {})
        settings = dict(economics=policy, warnings=signals)
        selection = {"stability": {"contingency": settings, **(stable or {})}}
        return label, experiment(seed, orders, fees, options | params, selection, {}, wait)

    for seed in (11, 19, 42, 76):
        yield trial(seed, "shared")
        yield trial(seed, "surprise", signals=None)
        yield trial(seed, "false_alarm", faults=[], economy={"standby_bps": quotes})
        yield trial(seed, "mixed_quotes", economy={"standby_bps": quotes})
        yield trial(seed, "expensive", economy={"standby_bps": [2500] * 12})
        yield trial(seed, "warned_grid", signals=None, alerts=[event])
        yield trial(seed, "blocked_grid", routing={"neighbors": 2})
        yield trial(seed, "blackout", groups=[dict(grid, lines=list(range(1, 13)))])
        yield trial(seed, "overlap", groups=[grid, depot], wait=1,
                    faults=[event, dict(group=2, start=13, months=3, remaining=1)],
                    stable={"outages": [dict(start=11, months=6)]})
        yield trial(seed, "cash_gap", cash=50, income=12, raw_cut_bps=7500, wait=2,
                    economy={"buyer_bps": 7500, "advance_units": 5})
        yield trial(seed, "fast_refund", economy={"refund_every": 1, "advance_units": 6})
        yield trial(seed, "free", prices={"rush_bps": 0, "booking_bps": 0})
        series = [dict(group=1 + i % 2, start=8 + 10 * i, months=3, remaining=i % 2)
                  for i in range(12)]
        yield trial(seed, "decade", groups=[grid, depot], months=120, faults=series,
                    alerts=series[::3], signals=[dict(start=s["start"], months=2, lines=4)
                                                for s in series[::2]],
                    orders=[dict(start=5 + i * 10, months=4, lots=i % 3) for i in range(12)],
                    income=18, raw_cut_bps=5000, cash=160, wait=2, economy={"standby_bps": quotes})


def verify(report):
    check(report)
    rules = report.experiment.contingency.economics
    stress = report.forecast_stress
    control = stress.contingency
    assert not control.retained.economics.totals.refunded
    assert not control.producer_only.economics.totals.buyer.fee
    for path in [stress.issued, *(p for p in vars(control).values() if p)]:
        b, e = path.economics.totals, path.emergency
        pool = path.economics.funding.pool if path.economics.funding else None
        assert b.buyer.fee + b.maker.fee + (pool.spent if pool else 0) == path.costs.booking
        assert e.cash_draw + b.rush_change == e.paid + b.refunded + e.credit
        assert b.buyer.draw == b.buyer.paid + b.buyer.change
        assert b.maker.draw + b.refunded == (
            b.maker.paid + b.rush_change + b.cash_back + b.maker.change
        )
        for account in (b.buyer, b.maker):
            assert account.fee == account.due + account.paid
    for trial in report.trials[-4:]:
        previous = [Allocation()] * 12
        for month in trial.timeline:
            detail = month.incident.economics
            plan = detail.decision
            assert plan.samples < month.month
            assert len(plan.selected) == month.incident.totals.standby
            assert len({(q.maker, q.slot) for q in plan.selected}) == len(plan.selected)
            assert len({(q.buyer, q.lot) for q in plan.selected}) == len(plan.selected)
            for q, route in zip(plan.selected, month.incident.routes, strict=True):
                assert (q.buyer, q.maker) == (route.buyer, route.maker)
                assert q.net > Decimal(10 * rules.minimum_bps).scaleb(-4)
                assert all(rules.groups[g - 1].risk_bps < 10000 for g in q.groups)
            for old, cur in zip(previous, detail.lines, strict=True):
                for prev, now in ((old.buyer, cur.buyer), (old.maker, cur.maker)):
                    assert 0 <= now.change < 1 and now.due >= 0
                    assert prev.due + now.fee == now.paid + now.due
                assert old.buyer.change + cur.buyer.draw == cur.buyer.paid + cur.buyer.change
                assert old.maker.change + cur.maker.draw + cur.refunded == (
                    cur.maker.paid + cur.maker.change + cur.rush_change + cur.cash_back
                )
            previous = detail.lines
        assert not trial.forecast.emergency.credit
        fees = trial.forecast.economics.totals
        assert ("BOOKING_DEBT" in trial.objections) == bool(fees.buyer.due + fees.maker.due)


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    with (
        (out / "comparison.csv").open("w", newline="", encoding="utf-8") as stream,
        (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as summary,
        (out / "routes.csv").open("w", newline="", encoding="utf-8") as log,
    ):
        writer = csv.writer(stream, lineterminator="\n")
        compact = csv.writer(summary, delimiter=";", lineterminator="\n")
        details = csv.writer(log, lineterminator="\n")
        writer.writerow([
            "scenario", "seed", "months", "policy", "standby", "lost", "made", "standby_cost",
            "shared", "rejected", "expected", "buyer", "maker", "unpaid", "rush_paid", "refunded",
            "cash_back", "credit", "produced", "waiting", "expired", "value", "recommended",
        ])
        compact.writerow([
            "Опыт", "Номер", "Месяцы", "Назначено", "Сорвано", "Выполнено", "Выпуск",
            "Ценность", "Разница против подбора по количеству", "Эффект учёта общих рисков",
            "Разница против поиска после сбоя", "Эффект возврата аванса",
            "Разница против оплаты изготовителем", "Вернули авансов", "Доля покупателей",
            "Доля изготовителей", "Осталось оплатить", "Выбор",
        ])
        details.writerow([
            "scenario", "seed", "month", "buyer", "maker", "lot", "slot", "groups", "survival",
            "signal", "unmet", "ready", "opportunity", "fee", "net", "status",
        ])
        for label, spec in cases():
            print(label, spec.seed, flush=True)
            report = compare_joint(spec)
            verify(report)
            stress = report.forecast_stress
            if spec.seed == 42 and label in ("shared", "overlap", "cash_gap"):
                (out / f"{label}-42.json").write_bytes(TypeAdapter(JointReport).dump_json(report))
            for key, plan in {"issued": stress.issued, **vars(stress.contingency)}.items():
                if plan is None:
                    continue
                e, a = plan.emergency, plan.economics
                b = a.totals
                writer.writerow([
                    label, spec.seed, spec.months, key, e.standby, e.standby_lost, e.made,
                    e.standby_cost, a.selected_shared, a.rejected, a.expected_net, b.buyer.fee,
                    b.maker.fee, b.buyer.due + b.maker.due, e.paid, b.refunded, b.cash_back,
                    e.credit, plan.produced, plan.waiting, plan.lost, plan.value,
                    report.recommended,
                ])
            plan = stress.issued
            e, b = plan.emergency, plan.economics.totals
            controls = ["unfiltered", "blind", "reactive", "retained", "producer_only"]
            compact.writerow([
                label, spec.seed, spec.months, e.standby, e.standby_lost, e.made, plan.produced,
                plan.value, *(plan.value - getattr(stress.contingency, k).value for k in controls),
                b.refunded, b.buyer.fee, b.maker.fee, b.buyer.due + b.maker.due, report.recommended,
            ])
            for m in report.trials[-1].timeline:
                selected = m.incident.economics.decision.selected
                for q, route in zip(selected, m.incident.routes, strict=True):
                    details.writerow([
                        label, spec.seed, m.month, q.buyer, q.maker, q.lot, q.slot,
                        " ".join(map(str, q.groups)), q.survival, q.signal, q.unmet, q.ready,
                        q.opportunity, q.fee, q.net, route.status,
                    ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    run(parser.parse_args().out)
