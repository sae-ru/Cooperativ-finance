"""Replay identical shocks for inventory and supplier policies with independent balance checks."""

import csv
import sys
from pathlib import Path

from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
)


def scenarios():
    for n in (12, 24, 60, 120):
        yield str(n), {"months": n}, {}
    for key, options in [
        ("separate", {"neighbors": 0}),
        ("one", {"neighbors": 1}),
        ("dense", {"neighbors": 11}),
        ("no_opening", {"initial": 0}),
        ("transfer_only", {"substitute": False}),
        ("transfer_one", {"substitute": False, "loss_limit": 1}),
        ("replace_only", {"transfer": False}),
        ("fair_transfer", {"transfer_price": 3}),
        ("free_storage", {"storage_cost": 0}),
        ("costly_storage", {"storage_cost": 5}),
        ("free_freight", {"freight": 0}),
        ("costly_freight", {"freight": 6}),
        ("limit_5", {"loss_limit": 5}),
        ("limit_25", {"loss_limit": 25}),
    ]:
        yield key, {}, options
    yield "scarce", {"income": 9, "raw_cut_bps": 9500, "demand_cut_bps": 8000}, {}
    yield "warehouse", {"coordination": {"storage": 36}}, {"initial": 3, "transfer_price": 3}


def verify(spec, trial):
    owned = 12 * spec.routing.initial
    cash, wallets = 12 * spec.cash - 4 * owned, 12 * spec.wallet
    raw = debt = loss = 0
    balance = spec.initial
    audit = trial.audit
    assert len(audit.members) == 24
    assert sum(m.first_breach is not None for m in audit.members) == audit.breaches
    assert sum(m.direct_loss for m in audit.members) == sum(m.routing.loss for m in trial.timeline)
    if trial.mode.startswith("SAFE"):
        assert audit.worst_loss <= spec.routing.loss_limit
    if trial.mode.startswith("LOCAL"):
        assert not (audit.breaches or audit.transferred or audit.replaced or audit.worst_drop)
    for m in trial.timeline:
        c, r = m.coordination, m.routing
        owned += c.bought - c.used
        raw += m.delivered - m.produced + c.used - c.bought
        cash += 4 * (m.produced + c.used - c.bought) - c.discount - m.premium - m.rebuilt
        cash -= r.paid + r.freight
        wallets += m.income - 8 * m.produced + c.discount
        debt += r.storage - r.paid
        balance += m.premium - m.indemnity
        loss += m.loss - m.personal - m.indemnity
        assert owned == c.owned and 0 <= owned <= spec.coordination.storage
        assert 0 <= raw == m.stock <= 36
        assert 0 <= r.spot <= r.replaced <= r.transferred + r.replaced <= m.produced
        assert r.freight == spec.routing.freight * (r.transferred + r.replaced)
        assert debt == r.debt >= 0 and r.storage == owned * spec.routing.storage_cost
        assert cash == m.cash >= 0 and wallets == m.wallet >= 0
        assert 0 <= balance == m.balance <= spec.rules.target
        assert loss == m.uncovered >= m.outstanding >= 0
        assert m.produced + m.buy_gap + m.finance_gap + m.material_gap == 36
        assert m.joint == bool(m.buy_gap and m.material_gap and m.unpaid)
        assert 0 <= c.urgent <= m.premium <= m.premium + c.deferred <= spec.premium


def main(out: Path):
    out.mkdir(exist_ok=True, parents=True)
    codec = TypeAdapter(JointReport)
    metrics = ["produced", "premium", "uncovered", "arrears", "defaults", "joint_months"]
    audit = [
        "transferred",
        "replaced",
        "storage",
        "freight",
        "worst_loss",
        "worst_drop",
        "breaches",
        "unfinished",
    ]
    pairs = []
    with (out / "trials.csv").open("w", newline="") as table:
        rows = csv.writer(table, lineterminator="\n")
        rows.writerow(
            ["scenario", "seed", "months", "mode", "recommended", *metrics, *audit, "debt"]
        )
        for label, settings, routing in scenarios():
            for seed in range(38, 47):
                spec = JointExperiment.model_validate(
                    {"seed": seed, "routing": routing, **settings}
                )
                report = compare_joint(spec)
                assert len({t.loss for t in report.trials}) == 1
                for trial in report.trials:
                    verify(spec, trial)
                    rows.writerow(
                        [
                            label,
                            seed,
                            spec.months,
                            trial.mode,
                            report.recommended,
                            *(getattr(trial, k) for k in metrics),
                            *(getattr(trial.audit, k) for k in audit),
                            trial.timeline[-1].routing.debt,
                        ]
                    )
                local, unlimited, guarded = report.trials[1::2]
                assert report.recommended == (
                    "SAFE"
                    if not guarded.audit.breaches and guarded.produced > local.produced
                    else "LOCAL"
                )
                pairs.append(
                    [
                        label,
                        seed,
                        spec.months,
                        spec.routing.loss_limit,
                        local.produced,
                        unlimited.produced,
                        guarded.produced,
                        guarded.uncovered - local.uncovered,
                        guarded.arrears - local.arrears,
                        guarded.joint_months - local.joint_months,
                        guarded.audit.transferred,
                        guarded.audit.replaced,
                        guarded.audit.storage,
                        guarded.timeline[-1].routing.debt,
                        guarded.audit.freight,
                        guarded.audit.worst_loss,
                        guarded.audit.worst_drop,
                        guarded.audit.breaches,
                        guarded.audit.unfinished,
                        "Перераспределение" if report.recommended == "SAFE" else "Исходный",
                    ]
                )
                if label == "60" and seed == 42:
                    (out / "60-42.json").write_bytes(codec.dump_json(report, indent=2) + b"\n")
            print(label, "verified", flush=True)
    with (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as table:
        rows = csv.writer(table, delimiter=";", lineterminator="\n")
        rows.writerow(
            [
                "Сценарий",
                "Календарь",
                "Месяцев",
                "Допуск на человека",
                "Исходный выпуск",
                "Выпуск без лимита",
                "Выпуск при лимите",
                "Изменение непокрытых потерь",
                "Изменение просрочки",
                "Изменение длительности тройного дефицита",
                "Передано",
                "Заменено",
                "Хранение",
                "Долг за хранение",
                "Доставка",
                "Макс. прямая потеря",
                "Макс. отставание",
                "Число превысивших допуск",
                "Месяцев без доказанного оптимума",
                "Выбор",
            ]
        )
        rows.writerows(pairs)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
