"""Reproduce the production and insurance scenarios. Run with PYTHONPATH=backend/src."""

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
    for key, controls in [
        ("no_stock", {"storage": 0}),
        ("no_discount", {"discount_bps": 0}),
        ("no_pacing", {"pace_bps": 0}),
        ("only_stock", {"pace_bps": 0, "discount_bps": 0}),
        ("only_discount", {"pace_bps": 0, "storage": 0}),
        ("only_pacing", {"storage": 0, "discount_bps": 0}),
    ]:
        yield key, {}, controls
    for key, params in [
        ("supply", {"raw_cut_bps": 0}),
        ("income", {"demand_cut_bps": 0}),
        ("no_surge", {"surge": 0}),
        ("weak", {"income": 9}),
        ("empty", {"initial": 0}),
        ("severe", {"raw_cut_bps": 9500, "demand_cut_bps": 8000}),
    ]:
        yield key, params, {}


def verify(spec, trial):
    cash, wallets = 12 * spec.cash, 12 * spec.wallet
    raw = owned = loss = 0
    balance = spec.initial
    for m in trial.timeline:
        c = m.coordination
        bought, used, discount = (c.bought, c.used, c.discount) if c else (0, 0, 0)
        owned += bought - used
        raw += m.delivered - m.produced + used - bought
        cash += 4 * (m.produced + used - bought) - discount - m.premium - m.rebuilt
        wallets += m.income - 8 * m.produced + discount
        loss += m.loss - m.personal - m.indemnity
        balance += m.premium - m.indemnity
        assert owned == (c.owned if c else 0) and 0 <= owned <= spec.coordination.storage
        assert 0 <= raw == m.stock <= 36
        assert cash == m.cash >= 0 and wallets == m.wallet >= 0
        assert 0 <= balance == m.balance <= spec.rules.target
        assert loss == m.uncovered >= m.outstanding >= 0
        assert m.produced + m.buy_gap + m.finance_gap + m.material_gap == 36
        assert m.joint == bool(m.buy_gap and m.material_gap and m.unpaid)
        assert 0 <= m.premium <= spec.premium
        if c:
            assert 0 <= c.urgent <= m.premium <= m.premium + c.deferred <= spec.premium
    assert trial.uncovered == loss
    assert trial.joint_months == sum(m.joint for m in trial.timeline)


def main(out: Path):
    out.mkdir(exist_ok=True, parents=True)
    codec = TypeAdapter(JointReport)
    fields = [
        "premium",
        "rebuilt",
        "loss",
        "personal",
        "indemnity",
        "uncovered",
        "produced",
        "buy_gap",
        "finance_gap",
        "material_gap",
        "missed",
        "extra",
        "defaults",
        "arrears",
        "joint_months",
        "longest_joint",
    ]
    decisions = ["bought", "used", "discount", "deferred"]
    with (out / "series.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter=";")
        writer.writerow(
            [
                "scenario",
                "seed",
                "months",
                "mode",
                *fields,
                *decisions,
                "owned_end",
                "outstanding_end",
            ]
        )
        for name, settings, controls in scenarios():
            for seed in range(38, 47):
                spec = JointExperiment.model_validate(
                    dict(settings, seed=seed, coordination=controls)
                )
                report = compare_joint(spec)
                assert len(report.trials) == 6 and len({t.loss for t in report.trials}) == 1
                if seed == 42 and name == "60":
                    (out / "60-42.json").write_bytes(codec.dump_json(report, indent=2))
                for trial in report.trials:
                    verify(spec, trial)
                    movements = [m.coordination for m in trial.timeline if m.coordination]
                    writer.writerow(
                        [
                            name,
                            seed,
                            spec.months,
                            trial.mode,
                            *[getattr(trial, f) for f in fields],
                            *[sum(getattr(d, f) for d in movements) for f in decisions],
                            movements[-1].owned if movements else 0,
                            trial.timeline[-1].outstanding,
                        ]
                    )
            file.flush()
            print(name, "OK", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
