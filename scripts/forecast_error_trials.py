"""Compare issued, fixed-window and hindsight demand plans on the same funded schedule."""

import csv
import sys
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import (
    PRICE,
    JointExperiment,
    JointReport,
    compare_joint,
)
from cooperative_clearing.modules.risk.domain.demand_forecast import sum_costs


def scenarios():
    drop = [{"start": 9, "months": 8, "lots": 1}]
    outage = [{"start": 9, "months": 4, "lots": 0}]
    yield "seasonal", [], {}, {}
    yield "surge", [
        {"start": 1, "months": 8, "lots": 1},
        {"start": 9, "months": 4, "lots": 3},
        {"start": 13, "months": 12, "lots": 1},
    ], {}, {}
    yield "step", drop, {}, {}
    yield "outage", outage, {}, {}
    yield "pulse", [{"start": 9, "months": 1, "lots": 0}], {}, {}
    yield "partial", [dict(outage[0], lines=5)], {}, {}
    yield "double", outage + [{"start": 16, "months": 5, "lots": 1}], {}, {}
    yield "under", drop, {"bias": -1}, {}
    yield "over", drop, {"bias": 1}, {}
    yield "slow", drop, {"confirm": 4}, {}
    yield "fast", drop, {"confirm": 1}, {}
    yield "free", drop, {"booking_bps": 0, "rush_bps": 0}, {}
    yield "expensive", drop, {"booking_bps": 200, "rush_bps": 1000}, {}
    yield "scarce", outage, {}, {"income": 9, "raw_cut_bps": 9500, "demand_cut_bps": 8000}
    yield "long", drop + [{"start": 40, "months": 10, "lots": 0}], {}, {"months": 60}


def verify(report: JointReport) -> None:
    stress = report.forecast_stress
    assert stress and report.recommended in {"LOCAL", "FORECAST", "RESERVED"}
    demand = report.experiment.demand
    assert demand and demand.priority and demand.priority.forecast
    fee = demand.priority.forecast.revision
    assert fee and len(report.trials) == 18
    assert not stress.static.costs.changes
    exact = stress.exact
    assert exact.error == exact.shortfall == exact.costs.idle == exact.costs.blocked == 0
    paths = {trial.mode: trial for trial in report.trials}
    assert not paths[report.recommended].objections
    for suffix in ("", "_CONTROL"):
        local = paths["LOCAL" + suffix]
        plan = paths["FORECAST" + suffix]
        path = paths["RESERVED" + suffix]
        assert path.premium == local.premium and path.uncovered == local.uncovered
        assert path.demand and path.demand.priority and path.forecast and path.forecast.costs
        assert plan.forecast and plan.forecast.costs == path.forecast.costs
        assert plan.forecast.current == path.forecast.current
        assert path.produced - plan.produced == path.demand.totals.additional
        assert path.forecast.used == path.produced - local.produced
        totals = path.demand.priority.totals
        assert totals.displaced == totals.first_displaced == totals.urgent_displaced == 0
        assert totals.local_shortfall == 0
        costs = path.forecast.costs
        assert path.forecast.line_costs and sum_costs(path.forecast.line_costs) == costs
        monthly = []
        for row, base in zip(path.timeline, local.timeline, strict=True):
            f = row.forecast
            assert row.demand and f and f.costs
            monthly.append(f.costs)
            assert f.used <= min(f.free_stock, f.quota)
            assert row.stock + f.used == base.stock
            assert row.cash == base.cash + f.maker_surplus
            assert row.wallet == base.wallet + f.wages - f.spent
            assert f.error == f.costs.under + f.costs.over
            assert f.protected == f.reserved + f.shortfall == row.demand.arrivals + f.costs.idle
            assert f.costs.unused <= f.costs.booking
            assert f.costs.total * 10000 == PRICE * (
                fee.booking_bps * f.reserved + fee.rush_bps * f.shortfall
            )
        assert sum_costs(monthly) == costs
    for case in (stress.static, stress.issued, exact):
        assert case.costs.total == case.costs.booking + case.costs.rush
        assert case.costs.total - exact.costs.total == case.costs.unused + (
            Decimal(case.shortfall * PRICE * (fee.rush_bps - fee.booking_bps)).scaleb(-4)
        )


def main(out: Path) -> None:
    out.mkdir(exist_ok=True, parents=True)
    codec = TypeAdapter(JointReport)
    writer = None
    with (
        (out / "comparison.csv").open("w", newline="", encoding="utf-8") as stream,
        (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as summary,
    ):
        pairs = csv.writer(summary, delimiter=";", lineterminator="\n")
        pairs.writerow([
            "Сценарий", "Номер", "Месяцев", "Ошибка до", "Ошибка после", "Срочных мест",
            "Простой", "Перенастроек", "Цена до", "Цена после", "Из них простой",
            "Выпуск до", "Выпуск после", "При точном спросе", "Возврат до", "Возврат после",
            "Изменение ценности", "Разница с точным спросом", "Выбор",
        ])
        for scenario, shocks, revision, options in scenarios():
            for seed in (38, 42, 43, 301, 304, 309):
                spec = JointExperiment.model_validate(
                    {
                        "seed": seed,
                        "months": 24,
                        "cash": 160,
                        "income": 18,
                        "raw_cut_bps": 3000,
                        **options,
                        "demand": {
                            "quiet_every": 4,
                            "wait_months": 0,
                            "recovery_months": 3,
                            "shocks": shocks or None,
                            "priority": {"forecast": {"revision": revision}},
                        },
                    }
                )
                report = compare_joint(spec)
                verify(report)
                stress = report.forecast_stress
                assert stress
                a, b, c = stress.static, stress.issued, stress.exact
                pairs.writerow([
                    scenario, seed, spec.months, a.error, b.error, b.shortfall, b.costs.idle,
                    b.costs.changes, str(a.costs.total).replace(".", ","),
                    str(b.costs.total).replace(".", ","), str(b.costs.unused).replace(".", ","),
                    a.produced, b.produced, c.produced, a.additional, b.additional,
                    str(b.value - a.value).replace(".", ","), str(b.value - c.value).replace(".", ","),
                    report.recommended,
                ])
                for name in ("static", "issued", "exact"):
                    item = getattr(stress, name)
                    metrics = asdict(item)
                    fees = metrics.pop("costs")
                    row = dict(
                        scenario=scenario,
                        seed=seed,
                        months=spec.months,
                        plan=name,
                        recommended=report.recommended,
                        **metrics,
                        **fees,
                        vs_static=item.value - stress.static.value,
                        vs_exact=item.value - stress.exact.value,
                    )
                    if writer is None:
                        writer = csv.DictWriter(stream, fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                if seed == 42 and scenario in ("step", "outage", "expensive"):
                    (out / f"{scenario}-{seed}.json").write_bytes(
                        codec.dump_json(report, indent=2) + b"\n"
                    )
            stream.flush()
            print(scenario, "verified", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
