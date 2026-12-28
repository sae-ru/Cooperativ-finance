"""Closed-month learning and all-or-nothing booking payments."""

import sys
from decimal import Decimal

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint
from cooperative_clearing.modules.risk.domain.backup_economics import (
    BackupDecision,
    BookingFunding,
    Pledge,
    choose_backups,
)
from cooperative_clearing.modules.risk.domain.booking_funding import (
    FundingMonth,
    Prepayment,
    Realization,
    calibrate,
)


def experiment(funding: dict[str, object], *, failure: bool = True) -> JointExperiment:
    contingency = {
        "warnings": [dict(start=12, months=3, lines=4)],
        "economics": {
            "groups": [dict(lines=list(range(1, 7)), risk_bps=10000)],
            "incidents": [dict(group=1, start=12, months=3)] if failure else None,
            "buyer_bps": 4000, "advance_units": 3, "funding": funding,
        },
    }
    revision = {
        "booking_bps": 40, "rush_bps": 500,
        "selection": {"stability": {"contingency": contingency}},
    }
    return JointExperiment.model_validate({
        "months": 16, "cash": 240, "income": 32, "seed": 42, "raw_cut_bps": 0,
        "routing": {"neighbors": 8},
        "demand": {
            "quiet_every": 4, "wait_months": 0, "recovery_months": 3,
            "shocks": [
                dict(start=5, months=7, lots=1), dict(start=12, months=1, lots=3, lines=4)
            ],
            "priority": {"forecast": {"revision": revision}},
        },
    })


DONOR = dict(role="maker", line=1, monthly=2, limit=6)


@pytest.mark.parametrize("settings", [
    {"prior_bps": 10001}, {"prior_lots": 0}, {"lookback": 0}, {"lookback": 121},
    {"pledges": []}, {"pledges": [DONOR, DONOR]}, {"pledges": [dict(DONOR, line=13)]},
    {"pledges": [dict(DONOR, through=17)]}, {"pledges": [dict(DONOR, start=17)]},
    {"pledges": [dict(DONOR, start=12, through=9)]}, {"pledges": [dict(DONOR, monthly=0)]},
    {"pledges": [dict(DONOR, limit=True)]}, {"pledges": [dict(DONOR, role="fund")]},
])
def test_invalid_mandates_and_windows(settings: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        experiment(settings)


def test_calibration_prior_bounds_and_expiry() -> None:
    policy = BookingFunding(lookback=2, prior_lots=2, prior_bps=2500)
    idle = Realization(0, Decimal(0), Decimal(0))
    observed = Realization(2, Decimal(10), Decimal(5))
    assert calibrate(policy, []).factor == Decimal("0.25")
    first = calibrate(policy, [observed])
    assert first.factor == Decimal("0.25") and first.limited and first.positive_months == 1
    second = calibrate(policy, [observed, observed])
    assert second.factor == Decimal("0.416667") and not second.limited
    assert calibrate(policy, [observed, idle, idle]).factor == Decimal("0.25")
    assert calibrate(policy, [Realization(2, Decimal(1), Decimal(-3))]).factor == 0
    assert calibrate(policy, [Realization(2, Decimal(1), Decimal(9))] * 2).factor == 1
    # Simultaneous deliveries under a common outage do not count as separate months.
    assert calibrate(policy, [Realization(30, Decimal(1), Decimal(20))]).limited


def test_gross_adjustment_keeps_full_price_and_strict_threshold() -> None:
    rule = experiment({}).contingency
    assert rule and rule.economics
    terms = rule.economics

    def quote(factor: str) -> BackupDecision:
        return choose_backups(
            terms, claims=[(False, 0, 0)], slots=[(6, 0)], warning=[0] * 12,
            neighbors=8, prices=[Decimal("0.04")] * 12, margin=3, price=10, history=[],
            factor=Decimal(factor),
        )

    decision = quote("0.25").selected[0]
    assert decision.raw_net == Decimal("1.16") and decision.net == Decimal("0.26")
    assert quote("0.075").rejected == 1
    assert not quote("0").selected


def confirm(
    ledger: Prepayment,
    *,
    month: int = 1,
    booking: str = "1",
    requests: tuple[int, int] = (1, 0),
    buyers: tuple[str, str] = ("0", "0"),
    makers: tuple[str, str] = ("0", "5"),
    plan: BackupDecision | None = None,
) -> FundingMonth:
    return ledger.confirm(
        month=month, calibration=calibrate(BookingFunding(), []),
        requested=list(requests), predicted=[1, 0], protected=[1, 0],
        plan=plan or BackupDecision(0, 0, 0, 0, []), share=Decimal("0.5"),
        buyer_room=list(map(Decimal, buyers)), maker_room=list(map(Decimal, makers)),
        booking=Decimal(booking), work=7,
    )[0]


def test_unfunded_lot_releases_all_partial_payments_and_grants() -> None:
    policy = BookingFunding(pledges=(Pledge(role="maker", line=2, monthly=1, limit=1),))
    ledger = Prepayment(policy)
    failed = confirm(ledger, booking="2", buyers=("0.3", "0"))
    assert failed.unfunded == Decimal("0.7") and not failed.gifts and not ledger.given
    assert all(x.reserved == x.buyer_charge == x.maker_charge == 0 for x in failed.lines)
    success = confirm(ledger, month=2)
    assert success.lines[0].reserved == 1 and len(success.gifts) == 2
    assert success.lines[1].maker_charge == 1


def test_named_account_scope_and_monthly_lifetime_and_expiry_limits() -> None:
    grant = Pledge(role="maker", line=2, monthly=1, limit=2, start=2, through=4)
    ledger = Prepayment(BookingFunding(pledges=(grant,)))
    for month in range(1, 6):
        result = confirm(ledger, month=month, requests=(3, 0))
        assert result.lines[0].reserved == int(month in (2, 3))
    assert not confirm(Prepayment(BookingFunding(pledges=(grant,))), month=5).gifts
    own = confirm(
        Prepayment(BookingFunding(pledges=(grant,))), month=2, requests=(1, 1),
        buyers=("0", "1"), makers=("0", "1"),
    )
    assert not own.gifts and [x.reserved for x in own.lines] == [0, 1]
    assert not confirm(Prepayment(BookingFunding())).gifts
    assert confirm(Prepayment(BookingFunding()), booking="0").lines[0].reserved == 1


def test_gifts_combine_only_with_full_coverage_and_no_double_spend() -> None:
    ledger = Prepayment(BookingFunding(pledges=(
        Pledge(role="maker", line=2, monthly=1, limit=2),
        Pledge(role="buyer", line=2, monthly=1, limit=2),
    )))
    result = confirm(ledger, booking="2", requests=(2, 0), buyers=("0", "10"))
    assert [x.reserved for x in result.lines] == [1, 0]
    assert result.lines[1].maker_charge == result.lines[1].buyer_charge == 1
    assert sum(g.amount for g in result.gifts) == 2
    assert result.unfunded == 2


def test_missing_inputs_and_fee_shortfall_cancel_only_standby() -> None:
    contingency = experiment({}).contingency
    assert contingency and contingency.economics
    plan = choose_backups(
        contingency.economics, claims=[(False, 0, 0)], slots=[(1, 0)], warning=[0] * 12,
        neighbors=1, prices=[Decimal(1)] * 12, margin=3, price=10, history=[], blind=True,
    )
    ledger = Prepayment(BookingFunding())
    assert confirm(ledger, plan=plan, booking="0").declined_work == 1
    result = confirm(ledger, plan=plan, booking="0", makers=("0", "7"))
    assert result.declined_fees == 1 and result.lines[0].reserved == 1
    success = confirm(ledger, plan=plan, booking="0", makers=("0", "7.5"), buyers=("0.5", "0"))
    assert success.lines[0].buyer_charge == success.lines[1].maker_charge == Decimal("0.5")
    grants = Prepayment(BookingFunding(pledges=(
        Pledge(role="maker", line=2, monthly=1, limit=1),
    )))
    paid = confirm(grants, plan=plan, booking="0", makers=("0", "8"))
    assert paid.gifts[0].standby and paid.gifts[0].amount == Decimal("0.5")
    assert paid.lines[1].maker_charge == 1 and paid.lines[0].buyer_charge == 0


def test_issued_fees_are_funded_each_month_without_access_to_todays_outage() -> None:
    policy: dict[str, object] = {"pledges": [DONOR]}
    report = compare_joint(experiment(policy))
    variant = compare_joint(experiment(policy, failure=False))
    trial, other = report.trials[-1], variant.trials[-1]
    assert trial.timeline[:11] == other.timeline[:11]
    x, y = trial.timeline[11].incident, other.timeline[11].incident
    assert x and y and x.economics and y.economics
    assert x.economics.funding == y.economics.funding
    assert x.economics.decision == y.economics.decision
    assert x.totals.made and not y.totals.made
    assert x.economics.funding and x.economics.funding.calibration.lots == 0
    later = trial.timeline[12].incident
    assert later and later.economics and later.economics.funding
    assert later.economics.funding.calibration.factor < Decimal("0.25")
    stress = report.forecast_stress
    assert stress and stress.contingency
    controls = stress.contingency
    assert controls.uncalibrated and controls.invoiced and controls.prior_only
    assert controls.self_funded and controls.self_funded.economics
    assert controls.self_funded.economics.funding
    assert not controls.self_funded.economics.funding.donated
    assert stress.issued.economics and stress.issued.economics.funding
    assert 0 < stress.issued.economics.funding.donated <= 6
    for path in report.trials[-4:]:
        assert "BOOKING_DEBT" not in (path.objections or ())
        for month in path.timeline:
            incident = month.incident
            assert incident and incident.economics and incident.economics.funding
            f = month.forecast
            assert f and f.costs
            money = incident.economics.totals
            assert money.maker.paid + money.buyer.paid == f.costs.booking
            assert not money.maker.due and not money.buyer.due
            assert sum(x.reserved for x in incident.economics.funding.lines) == f.reserved


def test_no_pledges_means_no_cross_subsidies_or_unpaid_capacity() -> None:
    report = compare_joint(experiment({}))
    stress = report.forecast_stress
    assert stress and stress.contingency and stress.issued == stress.contingency.self_funded
    row = report.trials[-1].timeline[0]
    assert row.incident and row.incident.economics and row.incident.economics.funding
    audit = row.incident.economics.funding
    assert not audit.gifts and sum(x.requested for x in audit.lines) == 36
    assert row.forecast and row.forecast.costs and not row.forecast.reserved
    assert not row.forecast.costs.booking and row.forecast.shortfall == 36
    assert row.incident.totals.unfunded and row.incident.totals.paid == row.forecast.costs.rush


def test_cli_preserves_explicit_zero_and_account_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    from cooperative_clearing import cli
    from cooperative_clearing.modules.clearing.stress import simulation

    captured: dict[str, object] = {}

    def collect_options(**options: object) -> dict[str, object]:
        captured.update(options)
        return {}

    monkeypatch.setattr(simulation, "run_stress", collect_options)
    monkeypatch.setattr(sys, "argv", [
        "coopctl", "stress-clearing", "--prepaid-booking", "--calibration-prior-bps", "0",
        "--maker-pledge", "1", "2", "6", "1", "12",
        "--buyer-pledge", "11", "1", "4", "3", "8",
    ])
    cli.main()
    assert captured["demand_options"] == {"priority": {
        "forecast": {"revision": {"selection": {"stability": {"contingency": {"economics": {
            "funding": {"prior_bps": 0, "pledges": [
                dict(DONOR, start=1, through=12),
                dict(role="buyer", line=11, monthly=1, limit=4, start=3, through=8),
            ]}
        }}}}}}
    }}
