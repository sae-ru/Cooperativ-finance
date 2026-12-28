"""Check paired production schedules on identical arrivals and funding shocks."""

import csv
import sys
from pathlib import Path

from order_priority_trials import reconcile
from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
)
from cooperative_clearing.modules.risk.domain.demand_forecast import total


def scenarios():
    retry = {"quiet_every": 4, "wait_months": 0, "recovery_months": 3}
    entry = {"first_months": [1] * 9 + [3, 5, 9]}
    funded = {"cash": 160, "income": 18, "raw_cut_bps": 3000}
    for n in (12, 60, 120):
        yield str(n), {"months": n}, retry, {}, {}
    yield "entry", {}, retry, entry, {}
    yield (
        "mixed",
        {},
        dict(retry, buyer_waits=[0, 1, 2] * 4),
        dict(entry, urgent_by_buyer=[0, 1, 2] * 4),
        {},
    )
    yield "funded", funded, retry, {}, {}
    yield "closed", funded, retry, {}, {"max_extra": 0}
    yield "one", funded, retry, {}, {"max_extra": 1}
    yield "mean", funded, retry, {}, {"season": 0}
    yield "wrong_season", funded, dict(retry, quiet_every=3), {}, {"season": 4}
    yield "unbuffered", funded, dict(retry, quiet_every=3), {}, {"season": 4, "buffer_bps": 0}
    yield "no_links", dict(funded, routing={"neighbors": 0}), retry, {}, {}
    yield "scarce", {"income": 9, "raw_cut_bps": 9500, "demand_cut_bps": 8000}, retry, entry, {}
    yield "flat", {}, {}, {}, {}


def check_schedule(spec, base, plan, path):
    f = path.forecast
    v = path.demand.priority.totals
    assert v.displaced == v.local_shortfall == v.first_displaced == v.urgent_displaced == 0
    assert path.uncovered == base.uncovered and path.premium == base.premium
    assert f.current == plan.forecast.current and f.used == f.received
    assert path.produced - plan.produced == path.demand.totals.additional
    assert path.produced - base.produced == f.used
    assert total(f.buyers) == total([r.forecast for r in path.timeline])
    assert f.used == sum(b.used for b in f.buyers)
    assert f.capacity == 36 * spec.months
    assert all(b.used <= b.quota and b.quota + b.protected <= b.capacity for b in f.buyers)
    previous = 0
    for a, b, c in zip(base.timeline, plan.timeline, path.timeline, strict=True):
        m = c.forecast
        assert m.used == c.produced - a.produced == m.current + c.demand.additional
        assert m.used <= min(m.free_stock, m.quota) and m.quota + m.protected <= 36
        assert m.current == b.forecast.current
        assert m.predicted == b.forecast.predicted and m.reserved == b.forecast.reserved
        assert m.current <= m.used and m.used - m.current <= m.affordable <= m.eligible
        assert c.stock == a.stock - m.used and c.delivered == a.delivered + previous <= 36
        assert c.cash == a.cash + m.maker_surplus and c.wallet == a.wallet + m.wages - m.spent
        assert not c.demand.priority.displaced and not c.demand.priority.local_shortfall
        previous = m.used


def main(out: Path):
    out.mkdir(exist_ok=True, parents=True)
    writer = None
    codec = TypeAdapter(JointReport)
    with (
        (out / "trials.csv").open("w", newline="") as log,
        (out / "comparison-ru.csv").open("w", encoding="utf-8-sig", newline="") as summary,
    ):
        pairs = csv.writer(summary, delimiter=";", lineterminator="\n")
        pairs.writerow(
            [
                "Сценарий",
                "Календарь",
                "Месяцев",
                "Спрос",
                "Прогноз",
                "Абсолютная ошибка",
                "Сверх резерва",
                "Зарезервировано",
                "Квота замен",
                "Замены новых",
                "Из очереди сверх плана",
                "После отказа",
                "Вытеснено новых",
                "Потери к своим запасам",
                "Выпуск без возврата",
                "Выпуск с возвратом",  # noqa: RUF001
                "Изменение ценности",
                "Причины отклонения",
                "Выбор",
            ]
        )
        for name, params, demand, priority, forecast in scenarios():
            for seed in [*range(38, 47), *range(301, 310)]:
                spec = JointExperiment.model_validate(
                    {
                        "seed": seed,
                        **params,
                        "demand": {**demand, "priority": {**priority, "forecast": forecast}},
                    }
                )
                report = compare_joint(spec)
                paths = {r.mode: r for r in report.trials}
                assert len(paths) == 18 and len({r.loss for r in report.trials}) == 1
                assert report.recommended in ("LOCAL", "FORECAST", "RESERVED")
                assert not paths[report.recommended].objections
                if name in ("closed", "no_links", "flat"):
                    assert report.recommended == "LOCAL"
                    assert paths["RESERVED"].forecast.used == 0
                for p in report.trials:
                    v = p.demand.priority
                    x = v.totals
                    f = p.forecast
                    a = p.demand.totals
                    suffix = "_CONTROL" if p.mode.endswith("_CONTROL") else ""
                    base = paths["LOCAL" + suffix]
                    reconcile(spec, p, base, paths[v.reference])
                    if f:
                        check_schedule(spec, base, paths["FORECAST" + suffix], p)
                    row = dict(
                        scenario=name,
                        seed=seed,
                        months=spec.months,
                        mode=p.mode,
                        recommended=report.recommended,
                        objections=",".join(p.objections),
                        produced=p.produced,
                        arrivals=a.arrivals,
                        immediate=a.immediate,
                        additional=a.additional,
                        recovered=a.recovered,
                        lost=a.lost,
                        waiting=a.waiting,
                        urgent=x.urgent_filled,
                        first=x.first_filled,
                        displaced=x.displaced,
                        urgent_displaced=x.urgent_displaced,
                        first_displaced=x.first_displaced,
                        local_shortfall=x.local_shortfall,
                        breaches=p.audit.breaches,
                        unfinished=p.audit.unfinished,
                        value=v.value,
                        difference=v.difference,
                    )
                    for k in (
                        "predicted",
                        "error",
                        "shortfall",
                        "reserved",
                        "protected",
                        "quota",
                        "current",
                        "used",
                        "eligible",
                        "affordable",
                    ):
                        row[k] = getattr(f, k) if f else ""
                    if writer is None:
                        writer = csv.DictWriter(log, fieldnames=list(row), lineterminator="\n")
                        writer.writeheader()
                    writer.writerow(row)
                    if p.mode == "RESERVED":
                        pairs.writerow(
                            [
                                name,
                                seed,
                                spec.months,
                                a.arrivals,
                                f.predicted,
                                f.error,
                                f.shortfall,
                                f.reserved,
                                f.quota,
                                f.current,
                                a.additional - a.recovered,
                                a.recovered,
                                x.displaced,
                                x.local_shortfall,
                                paths["FORECAST"].produced,
                                p.produced,
                                str(v.difference).replace(".", ","),
                                ", ".join(p.objections),
                                report.recommended,
                            ]
                        )
                if (name, seed) in {("60", 42), ("60", 301), ("funded", 42), ("mixed", 304)}:
                    (out / f"{name}-{seed}.json").write_bytes(
                        codec.dump_json(report, indent=2) + b"\n"
                    )
            print(name, "verified", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
