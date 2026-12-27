"""Reproduce the paired gain-sharing experiments with independent ledger checks."""

import csv
import sys
from dataclasses import replace
from pathlib import Path

from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
)


def scenarios():
    for months in (12, 24, 60, 120):
        yield str(months), {"months": months}, {}, {}
    for label, sharing in [
        ("no_pool", {"pool_bps": 0}),
        ("half_pool", {"pool_bps": 5000}),
        ("full_pool", {"pool_bps": 10000}),
        ("no_floor", {"protect_bps": 0}),
        ("half_floor", {"protect_bps": 5000}),
        ("no_reserve", {"reserve_lots": 0}),
        ("reserve_4", {"reserve_lots": 4}),
        ("reserve_6", {"reserve_lots": 6}),
        ("reserve_12", {"reserve_lots": 12}),
        ("no_dividends", {"reserve_lots": 1000}),
    ]:
        yield label, {}, {}, sharing
    yield "no_links", {}, {"neighbors": 0}, {}
    yield "dense", {}, {"neighbors": 11}, {}
    yield "transfer", {}, {"transfer_price": 3}, {}
    yield "tolerance", {}, {"loss_limit": 5}, {}
    yield "scarce", {"income": 9, "raw_cut_bps": 9500, "demand_cut_bps": 8000}, {}, {}
    yield (
        "scarce_6",
        {"income": 9, "raw_cut_bps": 9500, "demand_cut_bps": 8000},
        {},
        {"reserve_lots": 6},
    )


def verify(spec, path):
    rules = spec.routing.sharing
    owned = 12 * spec.routing.initial
    cash, wallets = 12 * spec.cash - 4 * owned, 12 * spec.wallet
    inventory = debt = account = loss = 0
    insurance = spec.initial
    audit = path.audit
    totals = audit.sharing
    assert len(audit.members) == 24
    assert audit.breaches == sum(m.first_breach is not None for m in audit.members)
    assert totals.worst_wallet_gap == max(m.sharing.worst_wallet_gap for m in audit.members)
    assert audit.worst_loss <= spec.routing.loss_limit
    for m in path.timeline:
        c, r = m.coordination, m.routing
        s = r.sharing
        adaptive = path.mode.startswith(("BALANCED", "RECOVERY", "PRIORITY", "GUARDED"))
        assert bool(s) == (path.mode.startswith("SHARED") or adaptive)
        assert bool(r.dynamic) == adaptive
        if s:
            assert s.margin == max(0, (4 - spec.routing.freight) * (r.replaced + r.transferred))
            assert 0 <= s.contributed <= s.margin * rules.pool_bps // 10000
            assert s.opening == account
            account += s.contributed - s.paid - s.dividends
            target = rules.reserve_lots * 10
            if d := r.dynamic:
                assert 0 <= d.target <= target and 0 <= d.rate_bps <= rules.pool_bps
                target = d.target
                fresh = max(0, s.contributed - s.paid - max(0, s.balance - s.opening))
                assert (
                    0
                    <= d.insurance
                    <= min(
                        d.fund_gap,
                        d.premium_room,
                        fresh,
                        m.premium,
                        s.contributed * rules.adaptive.insurance_bps // 10000,
                    )
                )
                assert m.premium <= spec.premium
                assert not path.mode.endswith("_CONTROL") or m.premium == 0
                support = d.buyer_support + d.maker_support
                assert (
                    0
                    <= support
                    <= (account + s.dividends - s.balance - d.insurance)
                    * rules.adaptive.priority_bps
                    // 10000
                )
                account -= d.insurance + support
                assert s.balance == target or not (support or d.insurance)
            assert 0 <= account == s.balance <= target
            assert s.needed - s.paid == s.unpaid >= s.wallet_gap >= 0
            assert not (s.unpaid and (s.dividends or s.balance))
            assert not s.dividends or account == target
        cash += (
            4 * (m.produced + c.used - c.bought)
            - c.discount
            - m.premium
            - m.rebuilt
            - r.paid
            - r.freight
        )
        wallets += m.income - 8 * m.produced + c.discount
        assert cash + wallets == m.cash + m.wallet + account
        debt += r.storage - r.paid
        inventory += m.delivered - m.produced + c.used - c.bought
        owned += c.bought - c.used
        insurance += m.premium - m.indemnity
        loss += m.loss - m.personal - m.indemnity
        assert debt == r.debt >= 0 and r.storage == owned * spec.routing.storage_cost
        assert owned == c.owned and 0 <= owned <= spec.coordination.storage
        assert 0 <= inventory == m.stock <= 36
        assert 0 <= insurance == m.balance <= spec.rules.target
        assert loss == m.uncovered >= m.outstanding >= 0
        assert m.produced <= 36
        regular = m.produced - (m.demand.additional if m.demand else 0)
        assert regular + m.buy_gap + m.finance_gap + m.material_gap == (
            m.demand.arrivals if m.demand else 36
        )
    for member in audit.members:
        row = member.sharing
        net = row.compensation + row.dividend - row.contribution
        # The insurance part has already left cash in the monthly premiums.
        net += (row.buyer_support or 0) + (row.maker_support or 0) + (row.insurance or 0)
        assert 0 <= (row.insurance or 0) <= row.contribution
        if member.role == "BUYER":
            assert not row.contribution
            wallets += net
        else:
            cash += net
    assert cash == path.timeline[-1].cash and wallets == path.timeline[-1].wallet
    assert totals.margin == max(
        0, (4 - spec.routing.freight) * (audit.transferred + audit.replaced)
    )
    uses = totals.paid + totals.dividends + account
    if a := totals.adaptive:
        for name in ("buyer_support", "maker_support", "insurance"):
            assert getattr(a, name) == sum(getattr(m.sharing, name) for m in audit.members)
            assert getattr(a, name) == sum(getattr(m.routing.dynamic, name) for m in path.timeline)
            uses += getattr(a, name)
    assert totals.contributed == uses
    assert totals.contributed == sum(m.sharing.contribution for m in audit.members)
    assert totals.paid == sum(m.sharing.compensation for m in audit.members)
    shares = [m.sharing.dividend for m in audit.members]
    assert sum(shares) == totals.dividends and max(shares) - min(shares) <= 1


def main(out: Path):
    out.mkdir(exist_ok=True, parents=True)
    codec = TypeAdapter(JointReport)
    base = ["produced", "uncovered", "arrears", "premium", "buy_gap", "joint_months", "defaults"]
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
    with (
        (out / "trials.csv").open("w", newline="") as all_rows,
        (out / "comparison-ru.csv").open("w", newline="", encoding="utf-8-sig") as pairs,
    ):
        full = csv.writer(all_rows, lineterminator="\n")
        table = csv.writer(pairs, delimiter=";", lineterminator="\n")
        full.writerow(
            ["scenario", "seed", "months", "mode", "recommended", *base, *personal, *benefits]
        )
        table.writerow(
            [
                "Сценарий",
                "Календарь",
                "Месяцев",
                "Исходный выпуск",
                "Выпуск до выплат",
                "Выпуск при распределении",
                "Нарушения до",
                "Нарушения после",
                "Месяцев нехватки денег до",
                "Месяцев нехватки денег после",
                "Маржа",
                "Собрано",
                "Компенсации",
                "Распределено поровну",
                "Остаток",
                "Изменение просрочки",
                "Изменение непокрытого ущерба",
                "Выбор",
            ]
        )
        for label, params, routing, sharing in scenarios():
            for seed in range(38, 47):
                spec = JointExperiment.model_validate(
                    {"seed": seed, **params, "routing": {**routing, "sharing": sharing}}
                )
                report = compare_joint(spec)
                assert len({t.loss for t in report.trials}) == 1
                for t in report.trials:
                    verify(spec, t)
                    full.writerow(
                        [
                            label,
                            seed,
                            spec.months,
                            t.mode,
                            report.recommended,
                            *(getattr(t, k) for k in base),
                            *(getattr(t.audit, k) for k in personal),
                            *(getattr(t.audit.sharing, k) for k in benefits),
                        ]
                    )
                orig, prior, now = report.trials[1::2]
                selected = next(t for t in report.trials if t.mode == report.recommended)
                assert not selected.audit.breaches
                assert selected is orig or selected.produced > orig.produced
                if label == "no_links":
                    for ref, matched in zip(report.trials[:2], report.trials[-2:], strict=True):
                        for x, y in zip(ref.timeline, matched.timeline, strict=True):
                            assert replace(y, routing=replace(y.routing, sharing=None)) == x
                s = now.audit.sharing
                table.writerow(
                    [
                        label,
                        seed,
                        spec.months,
                        orig.produced,
                        prior.produced,
                        now.produced,
                        prior.audit.breaches,
                        now.audit.breaches,
                        prior.audit.sharing.wallet_months,
                        s.wallet_months,
                        s.margin,
                        s.contributed,
                        s.paid,
                        s.dividends,
                        s.balance,
                        now.arrears - prior.arrears,
                        now.uncovered - prior.uncovered,
                        {"LOCAL": "Исходный", "SAFE": "Только замены", "SHARED": "Распределение"}[
                            selected.mode
                        ],
                    ]
                )
                if label in {"60", "reserve_6"} and seed == 42:
                    (out / f"{label}-42.json").write_bytes(
                        codec.dump_json(report, indent=2) + b"\n"
                    )
            print(label, "verified", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
