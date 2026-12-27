"""Only settled incremental margin can fund protection of other members."""

from itertools import permutations

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.risk.domain.gain_sharing import (
    Participant,
    SharingRules,
    distribute,
)


def test_capture_uses_cash_backed_increment_and_never_resells_a_previous_gain() -> None:
    rules = SharingRules(pool_bps=10000, reserve_lots=1)
    people = {
        "maker": Participant(earnings=20, change=17, free=12),
        "other": Participant(earnings=6, change=0, free=18),
        "stock": Participant(earnings=-4, change=-3, free=10),
        "buyer": Participant(earnings=0, change=-2, free=0, wallet=3, floor=7),
    }
    trial = distribute(rules, 10, people)
    t = trial.totals
    assert (t.margin, t.contributed, t.needed, t.paid, t.balance, t.dividends) == (
        22,
        12,
        7,
        7,
        5,
        0,
    )
    assert trial.lines["maker"].contribution == 12 and trial.lines["other"].contribution == 0
    assert trial.lines["buyer"].compensation == 4 and trial.lines["stock"].compensation == 3
    assert t.wallet_need == 4 and not (t.wallet_gap or t.unpaid)
    closed = distribute(
        rules,
        10,
        {"maker": Participant(0, 17, 20), "buyer": Participant(0, -6, 0)},
        opening=t.balance,
    )
    assert closed.totals.contributed == 0 and closed.totals.paid == 5
    assert closed.totals.balance == 0 and closed.totals.unpaid == 1


def test_insufficient_budget_prioritizes_purchasing_power_without_double_compensation() -> None:
    rules = SharingRules(pool_bps=10000, reserve_lots=0)
    people = {
        "maker": Participant(8, 8, 8),
        "buyer": Participant(0, -3, 0, wallet=1, floor=6),
        "victim": Participant(-2, -8, 0),
    }
    trial = distribute(rules, 10, people)
    assert trial.totals.margin == trial.totals.contributed == 6
    assert trial.lines["buyer"].compensation == 5
    assert trial.lines["victim"].compensation == 1
    assert trial.totals.unpaid == 7 and trial.totals.wallet_gap == 0
    assert trial.totals.dividends == 0
    none = distribute(SharingRules(pool_bps=0), 10, people)
    assert none.totals.unpaid == 13 and none.totals.wallet_gap == 5
    assert none.totals.balance == none.totals.paid == 0


def test_dividend_remainders_rotate_across_members_and_preserve_exact_cash() -> None:
    rules = SharingRules(pool_bps=5000, reserve_lots=0)
    people = {"donor": Participant(5, 4, 5), "b": Participant(0, 0, 0), "a": Participant(0, 0, 0)}
    cursor = 0
    totals = dict.fromkeys(people, 0)
    for order in permutations(people):
        trial = distribute(rules, 10, {k: people[k] for k in order}, cursor=cursor)
        assert trial.totals.dividends == 2 and trial.totals.balance == 0
        assert sum(x.net for x in trial.lines.values()) == 0
        cursor = trial.cursor
        for k, line in trial.lines.items():
            totals[k] += line.dividend
    assert set(totals.values()) == {4}


def test_savings_and_a_wealth_surplus_cannot_create_liquidity() -> None:
    rules = SharingRules()
    x = distribute(
        rules,
        10,
        {
            "seller": Participant(0, 100, 100),
            "maker": Participant(10, 100, 0),
            "buyer": Participant(6, 5, 10, wallet=4, floor=4),
        },
    )
    assert x.totals.contributed == x.totals.dividends == 0
    for params in (
        {"pool_bps": 10001},
        {"protect_bps": -1},
        {"reserve_lots": True},
        {"forgive": True},
    ):
        with pytest.raises(ValidationError):
            SharingRules.model_validate(params)


def test_shared_path_is_fully_financed_and_compared_to_matched_local_wallets() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment.model_validate({"months": 60, "seed": 42, "routing": {"sharing": {}}})
    report = compare_joint(spec)
    local, safe, shared = report.trials[1::2]
    assert (local.mode, safe.mode, shared.mode) == ("LOCAL", "SAFE", "SHARED")
    assert safe.produced == 815 and local.produced == 643
    assert safe.audit and safe.audit.sharing
    assert safe.audit.sharing.margin == 75 * (10 - 4 - 2 - 1)
    assert safe.audit.sharing.contributed == 0
    assert spec.routing and spec.routing.sharing
    for path in report.trials[-2:]:
        previous = 0
        combined = 12 * (spec.cash + spec.wallet - 4 * spec.routing.initial)
        assert path.audit and path.audit.sharing
        audit = path.audit.sharing
        assert not path.audit.worst_loss
        for month in path.timeline:
            r, c = month.routing, month.coordination
            assert r and c and r.sharing
            s = r.sharing
            assert s.opening == previous
            assert s.margin <= 4 * (r.replaced + r.transferred)
            assert s.contributed <= s.margin * spec.routing.sharing.pool_bps // 10000
            assert s.balance == s.opening + s.contributed - s.paid - s.dividends
            assert s.unpaid == s.needed - s.paid >= s.wallet_gap >= 0
            assert not (s.dividends and s.unpaid)
            assert 0 <= s.balance <= 10 * spec.routing.sharing.reserve_lots
            previous = s.balance
            combined += month.income - month.premium - month.rebuilt - r.paid - r.freight
            combined -= 4 * (month.produced - c.used + c.bought)
            assert combined == month.cash + month.wallet + s.balance
        assert audit.contributed == audit.paid + audit.dividends + audit.balance
        assert audit.contributed == sum(
            m.sharing.contribution for m in path.audit.members if m.sharing
        )
        assert audit.paid == sum(m.sharing.compensation for m in path.audit.members if m.sharing)
        assert audit.dividends == sum(m.sharing.dividend for m in path.audit.members if m.sharing)
    assert report.recommended in {"LOCAL", "SHARED", "SAFE"}
    winner = next(t for t in report.trials if t.mode == report.recommended)
    assert winner.audit and not winner.audit.breaches and winner.audit.sharing
    assert not winner.audit.sharing.worst_wallet_gap
    assert winner is local or winner.produced > local.produced


def test_no_extra_orders_no_payments_and_no_peeking_at_the_next_crisis() -> None:
    from dataclasses import replace

    from cooperative_clearing.modules.clearing.stress.insurance import Shock, _tape
    from cooperative_clearing.modules.clearing.stress.joint import (
        JointExperiment,
        compare_joint,
        replay,
    )

    none = JointExperiment.model_validate(
        {"months": 12, "routing": {"neighbors": 0, "sharing": {}}}
    )
    a, _, b = compare_joint(none).trials[1::2]
    for month, compared in zip(a.timeline, b.timeline, strict=True):
        assert compared.routing
        assert month == replace(compared, routing=replace(compared.routing, sharing=None))
    assert a.produced == b.produced and b.audit and b.audit.sharing
    assert b.audit.sharing.contributed == b.audit.sharing.paid == b.audit.sharing.dividends == 0
    spec = JointExperiment.model_validate({"months": 24, "routing": {"sharing": {}}})
    tape = _tape(spec)
    before = replay(spec, tape)
    tape[14] = [Shock(i, 150, 0, True) for i in range(4)]
    after = replay(spec, tape)
    for x, y in zip(before.trials, after.trials, strict=True):
        assert x.timeline[:14] == y.timeline[:14]
        assert x.timeline[14].routing == y.timeline[14].routing


def test_match_primary_purchases_and_reserve_the_next_lot_before_extra_demand() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    rules = SharingRules(protect_bps=10000)
    # 20 available, matched household spent 10 and held 10. A second sale
    # cannot consume the protected 10 and trigger a compensation transfer.
    assert rules.purchase_budget(20, 10, 10, 10) == 10
    assert rules.purchase_budget(8, 10, 10, 10) == 8
    assert rules.purchase_budget(35, 10, 10, 10) == 25
    spec = JointExperiment.model_validate({"months": 60, "seed": 42, "routing": {"sharing": {}}})
    report = compare_joint(spec)
    guarded = report.trials[-1]
    assert guarded.audit and guarded.audit.sharing
    assert guarded.audit.sharing.wallet_months == 6
    assert guarded.audit.worst_drop == 0 and guarded.audit.breaches == 1
    assert report.recommended == "LOCAL"
    more = compare_joint(
        JointExperiment.model_validate(
            {"months": 60, "seed": 42, "routing": {"sharing": {"reserve_lots": 6}}}
        )
    )
    best = more.trials[-1]
    assert more.recommended == "SHARED" and best.audit and best.audit.sharing
    assert best.audit.breaches == 0 and best.audit.sharing.worst_wallet_gap == 0
    assert best.audit.sharing.dividends > 0 and best.audit.sharing.paid > 0
    assert any(
        m.routing and m.routing.sharing and m.routing.sharing.paid > m.routing.sharing.contributed
        for m in best.timeline
    )
    assert (
        max(m.sharing.dividend for m in best.audit.members if m.sharing)
        - min(m.sharing.dividend for m in best.audit.members if m.sharing)
        <= 1
    )
    assert guarded.produced > report.trials[1].produced


def test_gain_sharing_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json
    import sys

    from cooperative_clearing.cli import main

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coopctl",
            "stress-clearing",
            "--share-gains",
            "--insurance-months",
            "12",
            "--pool-bps",
            "9000",
            "--protect-bps",
            "6000",
            "--reserve-lots",
            "3",
        ],
    )
    main()
    result = json.loads(capsys.readouterr().out)["joint_crisis"]
    assert result["experiment"]["routing"]["sharing"] == {
        "pool_bps": 9000,
        "protect_bps": 6000,
        "reserve_lots": 3,
    }
    assert result["trials"][-1]["mode"] == "SHARED"
