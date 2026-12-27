"""Dated budgets, liquidity shocks, protected balances and rolling forecasts."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.cash_forecast import forecast_cash
from cooperative_clearing.modules.risk.domain.insurance import InsuranceRules
from cooperative_clearing.shared.domain.errors import DomainError

TODAY = date(2028, 2, 27)


def payment(day: int, payer: str, receiver: str, amount: str, late: bool = False) -> Payment:
    return Payment(
        f"{day}-{payer}-{receiver}", payer, receiver, TODAY + timedelta(days=day), D(amount), late
    )


def test_stress_excludes_same_day_and_late_receipts_and_stops_a_related_group() -> None:
    rows = [
        payment(0, "a", "p", "7"),
        payment(1, "b", "p", "8"),
        payment(2, "c", "p", "16"),
        payment(0, "late", "p", "90", True),
        payment(2, "p", "d", "30"),
    ]
    result = forecast_cash("p", TODAY, D(20), rows, {}, {"a": "x", "b": "x"}, 0, 0)
    assert result.normal_low == 5
    assert result.stressed_low == -10 and result.no_receipts == -10
    assert result.critical_day == result.first_gap == date(2028, 2, 29)
    separate = forecast_cash("p", TODAY, D(20), rows, {}, {}, 0, 0)
    assert separate.stressed_low == -3
    assert forecast_cash("p", TODAY, D(20), list(reversed(rows)), {}, {}, 0, 0) == separate


def test_peak_window_shifts_and_protection_is_rounded_up_exactly_once() -> None:
    rows = [payment(0, "p", "x", "6.01"), payment(6, "p", "x", "2"), payment(7, "p", "x", "5")]
    order_day = TODAY + timedelta(days=7)
    result = forecast_cash("p", TODAY, D(25), rows, {order_day: D("2.01")}, {}, 2500, 2)
    assert result.peak == D("9.01") and result.reserve == D("2.26")
    assert result.planned == D("2.01") and result.no_receipts == D("7.72")
    assert result.normal_low == D("9.98") and result.stressed_low == D("7.72")
    assert result.first_gap is None
    assert forecast_cash("p", TODAY, D(25), rows, {}, {}, 0, 2).no_receipts == D("11.99")
    with pytest.raises(DomainError):
        forecast_cash("p", TODAY, D(25), rows, {order_day: D("1.001")}, {}, 0, 2)


def test_reserve_rule_is_strict_and_preserves_prior_signed_terms() -> None:
    terms = dict(
        target="150",
        floor="10",
        deductible="1",
        claim_limit="40",
        group_limit="100",
        share_bps=8000,
    )
    rules = InsuranceRules.model_validate(terms)
    assert rules.model_dump(mode="json") == terms
    for invalid in (-1, 10001, True, "1000"):
        with pytest.raises(ValidationError):
            InsuranceRules.model_validate({**terms, "reserve_bps": invalid})
    assert InsuranceRules.model_validate({**terms, "reserve_bps": 0}).reserve_bps == 0


def test_joint_crisis_reconciles_every_wallet_stock_and_claim_and_does_not_double_count() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment(months=60)
    report = compare_joint(spec)
    assert report == compare_joint(spec)
    fixed, current, protected, early = report.trials
    assert len({t.loss for t in report.trials}) == 1
    assert early.joint_months > 0 and early.first_joint is not None
    assert not fixed.premium and not protected.premium
    assert current.extra > 0 and early.extra < current.extra
    assert len({m.reserve for m in early.timeline}) > 1
    assert any(m.withheld for m in early.timeline)
    for trial in report.trials:
        assert len(trial.timeline) == spec.months
        cash, wallet, fund = 12 * spec.cash, 12 * spec.wallet, spec.initial
        stock = loss = 0
        for m in trial.timeline:
            cash += 4 * m.produced - m.rebuilt - m.premium
            wallet += m.income - 8 * m.produced
            stock += m.delivered - m.produced
            fund += m.premium - m.indemnity
            loss += m.loss - m.personal - m.indemnity
            assert cash == m.cash >= 0 and m.wallet == wallet >= 0
            assert 0 <= m.stock == stock <= 36
            assert 0 <= m.balance == fund <= spec.rules.target
            assert loss == m.uncovered >= m.outstanding >= 0
            assert m.produced + m.buy_gap + m.finance_gap + m.material_gap == 36
            assert m.joint == bool(m.buy_gap and m.material_gap and m.unpaid)
            assert 0 <= m.protected <= m.reserve and m.protected <= m.cash
            assert 0 <= m.extra <= m.missed
            assert 0 <= m.premium <= spec.premium
        assert sum(r.joint for r in trial.timeline) == trial.joint_months
        assert sum(r.produced for r in trial.timeline) == trial.produced
        assert trial.uncovered == loss


def test_joint_extremes_no_hidden_credit_and_zero_premium_counterfactual() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment(months=12, cash=0, income=0, wallet=0, initial=0)
    for trial in compare_joint(spec).trials:
        assert trial.produced == trial.premium == trial.rebuilt == trial.extra == 0
        assert trial.buy_gap == 36 * 12 and trial.joint_months == 0
    spec = JointExperiment(months=12, premium=0, raw_cut_bps=0)
    a, b, c, d = compare_joint(spec).trials
    assert a.timeline == b.timeline and c.timeline == d.timeline
    assert all(t.joint_months == 0 for t in (a, b, c, d))
    for bad in ({"raw_cut_bps": 10001}, {"demand_cut_bps": True}, {"wallet": -1}):
        with pytest.raises(ValidationError):
            JointExperiment.model_validate(bad)


def test_next_month_cash_need_uses_no_unseen_shocks() -> None:
    from cooperative_clearing.modules.clearing.stress.insurance import Shock
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, replay

    draft = JointExperiment(months=12, initial=0)
    tape: list[list[Shock]] = [[] for _ in range(12)]
    a = replay(draft, tape)
    tape[3] = [Shock(i, 300, 12, True) for i in range(4)]
    b = replay(draft, tape)
    for before, after in zip(a.trials, b.trials, strict=True):
        assert before.timeline[:3] == after.timeline[:3]
        assert before.timeline[3].premium == after.timeline[3].premium
        assert before.timeline[3].reserve == after.timeline[3].reserve
        assert after.timeline[4].delivered < before.timeline[4].delivered
    assert b.trials[-1].timeline[4].reserve != a.trials[-1].timeline[4].reserve


def test_control_and_triggered_cli_share_identical_loss_calendar(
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
            "--joint-crisis",
            "--insurance-months",
            "12",
            "--raw-cut-bps",
            "0",
            "--premium-surge",
            "0",
            "--seed",
            "40",
        ],
    )
    main()
    data = json.loads(capsys.readouterr().out)
    r = data["joint_crisis"]
    assert r["experiment"]["surge"] == 0 and len(r["trials"]) == 4
    assert all(not t["joint_months"] for t in r["trials"])
    assert r["trials"][0]["loss"] == data["insurance"]["comparisons"][0]["loss"]
    monkeypatch.setattr(
        sys, "argv", ["coopctl", "stress-clearing", "--joint-crisis", "--demand-cut-bps", "10001"]
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
