"""Paired policy comparisons, same settings on historical and separate calendars."""

import csv
import sys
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
        yield str(months), {"months": months}, {}, {}, {}
    for cap in (0, 6, 12):
        yield f"reserve_{cap}", {}, {}, {"reserve_lots": cap}, {}
    for label, adaptive in [
        ("window_1", {"window": 1}),
        ("window_12", {"window": 12}),
        ("no_insurance", {"insurance_bps": 0}),
        ("no_priority", {"priority_bps": 0}),
        ("all_priority", {"priority_bps": 10000}),
    ]:
        yield label, {}, {}, {}, adaptive
    yield "no_links", {}, {"neighbors": 0}, {}, {}
    yield "scarce", {"income": 9, "raw_cut_bps": 9500, "demand_cut_bps": 8000}, {}, {}, {}


def check_selection(report):
    for i, t in enumerate(report.trials):
        ref = report.trials[i % 2]
        failed = set()
        if i >= 2:
            if t.audit.breaches:
                failed.add("PERSONAL")
            if t.buy_gap > ref.buy_gap:
                failed.add("BUYERS")
            if t.arrears > ref.arrears:
                failed.add("PRODUCERS")
            if t.uncovered > ref.uncovered:
                failed.add("INSURANCE")
            if t.produced <= ref.produced:
                failed.add("OUTPUT")
        assert set(t.objections) == failed
    valid = [t for t in report.trials[1::2] if not t.objections]
    picked = next(t for t in valid if t.mode == report.recommended)
    assert picked.produced == max(t.produced for t in valid)


def main(out: Path):
    out.mkdir(exist_ok=True, parents=True)
    codec = TypeAdapter(JointReport)
    base = [
        "produced",
        "uncovered",
        "arrears",
        "premium",
        "buy_gap",
        "finance_gap",
        "joint_months",
        "defaults",
    ]
    personal = ["worst_drop", "breaches", "unfinished"]
    benefits = [
        "margin",
        "contributed",
        "paid",
        "dividends",
        "balance",
        "unpaid_months",
        "worst_wallet_gap",
        "wallet_months",
    ]
    decision = [
        "peak_target",
        "minimum_rate_bps",
        "maximum_rate_bps",
        "postponed",
        "insurance",
        "buyer_support",
        "maker_support",
    ]
    with (
        (out / "trials.csv").open("w", newline="") as all_rows,
        (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as pairs,
    ):
        full = csv.writer(all_rows, lineterminator="\n")
        table = csv.writer(pairs, delimiter=";", lineterminator="\n")
        full.writerow(
            [
                "scenario",
                "seed",
                "months",
                "mode",
                "recommended",
                "objections",
                *base,
                *personal,
                *benefits,
                *decision,
            ]
        )
        table.writerow(
            [
                "Сценарий",
                "Календарь",
                "Месяцев",
                "Свой запас",
                "Постоянная ставка",
                "Адаптивная ставка",
                "Дополнительная страховка",
                "Помощь покупателям",
                "Помощь производителям",
                "Компенсации",
                "Поровну",
                "Остаток резерва",
                "Изменение отказов по бюджету",
                "Изменение просрочки",
                "Изменение ущерба без покрытия",
                "Причины отказа от адаптивной схемы",
                "Выбор",
            ]
        )
        for label, params, routing, sharing, adaptive in scenarios():
            for seed in [*range(38, 47), *range(101, 110)]:
                spec = JointExperiment.model_validate(
                    {
                        "seed": seed,
                        **params,
                        "routing": {**routing, "sharing": {**sharing, "adaptive": adaptive}},
                    }
                )
                report = compare_joint(spec)
                assert len(report.trials) == 8 and len({t.loss for t in report.trials}) == 1
                check_selection(report)
                for t in report.trials:
                    verify(spec, t)
                    s = t.audit.sharing
                    full.writerow(
                        [
                            label,
                            seed,
                            spec.months,
                            t.mode,
                            report.recommended,
                            ",".join(t.objections),
                            *(getattr(t, k) for k in base),
                            *(getattr(t.audit, k) for k in personal),
                            *(getattr(s, k) for k in benefits),
                            *(getattr(s.adaptive, k, None) for k in decision),
                        ]
                    )
                ref, _, prior, now = report.trials[1::2]
                s = now.audit.sharing
                a = s.adaptive
                if label == "no_links":
                    assert not (
                        s.margin or s.balance or a.insurance or a.buyer_support or a.maker_support
                    )
                    assert ref.produced == now.produced and report.recommended == "LOCAL"
                if label == "no_insurance":
                    assert not a.insurance
                if label == "no_priority":
                    assert not (a.buyer_support or a.maker_support)
                table.writerow(
                    [
                        label,
                        seed,
                        spec.months,
                        ref.produced,
                        prior.produced,
                        now.produced,
                        a.insurance,
                        a.buyer_support,
                        a.maker_support,
                        s.paid,
                        s.dividends,
                        s.balance,
                        now.buy_gap - prior.buy_gap,
                        now.arrears - prior.arrears,
                        now.uncovered - prior.uncovered,
                        ", ".join(now.objections),
                        report.recommended,
                    ]
                )
                if (label, seed) in {("12", 102), ("60", 42), ("60", 101), ("reserve_6", 42)}:
                    (out / f"{label}-{seed}.json").write_bytes(
                        codec.dump_json(report, indent=2) + b"\n"
                    )
            print(label, "verified", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
