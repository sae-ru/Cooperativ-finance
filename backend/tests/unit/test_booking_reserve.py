"""Invariants for delayed voluntary contributions and cancellation projections."""

import sys
from decimal import Decimal
from itertools import product
from random import Random

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint
from cooperative_clearing.modules.risk.domain.backup_economics import (
    BackupDecision,
    BookingFunding,
    BookingReserve,
    Observation,
    Pledge,
)
from cooperative_clearing.modules.risk.domain.booking_funding import (
    FundingMonth,
    Prepayment,
    calibrate,
)
from cooperative_clearing.modules.risk.domain.booking_reserve import (
    Outlook,
    ReserveLedger,
    fair_batch,
)


def spec(**pool: object) -> JointExperiment:
    funding = dict(pool=dict(
        contributors=[dict(role="maker", line=i, monthly=1, limit=4) for i in range(1, 7)],
        holds=[dict(start=8, months=3)], target=6, payout_bps=2500,
    ) | pool)
    contingency = {
        "warnings": [dict(start=12, months=3, lines=4)],
        "economics": {
            "groups": [dict(lines=list(range(1, 7)), risk_bps=10000)],
            "incidents": [dict(group=1, start=12, months=3)],
            "buyer_bps": 4000, "advance_units": 3, "funding": funding,
        },
    }
    revision = {
        "booking_bps": 40, "rush_bps": 500,
        "selection": {"stability": {"contingency": contingency}},
    }
    return JointExperiment.model_validate({
        "months": 24, "cash": 240, "income": 32, "seed": 42, "raw_cut_bps": 0,
        "routing": {"neighbors": 8},
        "demand": {
            "quiet_every": 4, "wait_months": 0, "recovery_months": 3,
            "shocks": [
                dict(start=5, months=7, lots=1), dict(start=12, months=1, lots=3, lines=4)
            ],
            "priority": {"forecast": {"revision": revision}},
        },
    })


@pytest.mark.parametrize("bad", [
    {"floor": 7}, {"donor_bps": -1}, {"min_lines": 13}, {"payout_bps": 10001},
    {"max_streak": 0}, {"horizon": 25}, {"max_share_bps": True}, {"carry_bps": 10001},
    {"holds": [dict(start=24, months=2)]},
    {"contributors": [dict(role="buyer", line=1, monthly=2, limit=2, through=25)]},
])
def test_validate_pool_limits_and_horizon(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        spec(**bad)


def test_direct_gifts_cannot_reuse_a_pool_mandate() -> None:
    donor = Pledge(role="maker", line=3, monthly=1, limit=5)
    with pytest.raises(ValidationError):
        BookingFunding(pledges=(donor,), pool=BookingReserve(contributors=(donor,)))
    with pytest.raises(ValidationError):
        BookingFunding(pool=BookingReserve(contributors=(donor, donor)))
    hold = BookingReserve.model_validate({"holds": [
        dict(start=2, months=2, blocked_bps=7000), dict(start=3, months=2, blocked_bps=5000)
    ]})
    assert [hold.blocked(i) for i in range(1, 6)] == [0, 7000, 7000, 5000, 0]


def test_largest_fair_whole_batch_matches_brute_force() -> None:
    rng = Random(34)
    for _ in range(100):
        caps = [rng.randrange(5) for _ in range(4)]
        share, target = rng.choice([0, 2500, 3333, 5000, 7500, 10000]), rng.randrange(12)
        actual = fair_batch(caps, target, share, [rng.randrange(8) for _ in caps], rng.randrange(5))
        assert all(0 <= a <= c for a, c in zip(actual, caps, strict=True))
        assert max(actual) * 10000 <= sum(actual) * share
        assert sum(actual) == max(
            sum(row) for row in product(*(range(c + 1) for c in caps))
            if sum(row) <= target and max(row) * 10000 <= share * sum(row)
        )
    assert fair_batch([4, 4], 2, 10000, [4, 0], 0) == [0, 2]
    assert fair_batch([2, 2], 1, 10000, [0, 0], 1) == [0, 1]
    assert fair_batch([4, 4], 6, 2500, [0, 0], 0) == [0, 0]


def test_rest_liquidity_cap_expiry_and_no_fictitious_donor() -> None:
    grant = Pledge(role="buyer", line=1, monthly=4, limit=5, start=2, through=6)
    ledger = ReserveLedger(BookingReserve(
        contributors=(grant,), max_share_bps=10000, max_streak=1, donor_bps=2000,
    ))
    amounts = [
        ledger.close(m, 0, Decimal(0), [], {("buyer", 0): Decimal("14.99")}).donors[0]
        for m in range(1, 8)
    ]
    assert [d.deposit for d in amounts] == [0, 2, 0, 2, 0, 1, 0]
    assert amounts[2].resting and amounts[4].resting and amounts[-1].remaining == 0
    assert ledger.balance == 5


def confirm(
    ledger: Prepayment, month: int, cash: Decimal | int = 0, first: int = 1,
) -> FundingMonth:
    return ledger.confirm(
        month=month, calibration=calibrate(BookingFunding(), []),
        requested=[first, 1], predicted=[1, 1], protected=[0, 1],
        plan=BackupDecision(0, 0, 0, 0, []), buyer_room=[Decimal(0)] * 2,
        maker_room=[Decimal(cash), Decimal(0)], share=Decimal("0.5"),
        booking=Decimal(1), work=7,
        outlook=Outlook([1, 1], [], 4, 1, Decimal("0.5"), [0, 0]),
    )[0]


def test_no_current_deposits_as_coverage_or_partial_debits() -> None:
    pool = BookingReserve(
        contributors=(Pledge(role="maker", line=1, monthly=3, limit=3),),
        target=3, min_lines=2, max_share_bps=10000, donor_bps=10000,
        payout_bps=5000, floor=1,
    )
    ledger = Prepayment(BookingFunding(pool=pool))
    first = confirm(ledger, 1, cash=4)
    assert first.pool and first.pool.deposited == 3 and not first.pool.spent
    assert all(not line.reserved and not line.maker_charge for line in first.lines)
    next_row = confirm(ledger, 2)
    assert next_row.pool and next_row.pool.spent == 1
    assert next_row.pool.claims[0].protected and next_row.pool.claims[0].paid == 1
    assert next_row.pool.claims[0].buyer_paid == next_row.pool.claims[0].maker_paid
    assert next_row.pool.claims[1].paid == 0
    assert [line.reserved for line in next_row.lines] == [0, 1]
    last = confirm(ledger, 3)
    assert last.pool and last.pool.closing == 1
    after = confirm(ledger, 4)
    assert after.pool and not after.pool.budget and not after.pool.spent


def test_direct_assistance_and_pool_are_atomic_when_remaining_shortfall_is_too_large() -> None:
    pool = BookingReserve(target=4, min_lines=1, payout_bps=2000)
    direct = Pledge(role="maker", line=1, monthly=1, limit=3)
    ledger = Prepayment(BookingFunding(pool=pool, pledges=(direct,)))
    assert ledger.pool
    ledger.pool.balance = Decimal("0.3")
    row = confirm(ledger, 1, Decimal("0.5"), first=0)
    assert not row.gifts and not ledger.given and row.pool and row.pool.spent == 0
    ledger.pool.balance = Decimal("0.5")
    paid = confirm(ledger, 2, Decimal("0.5"), first=0)
    assert paid.pool and paid.pool.spent == Decimal("0.5")
    assert len(paid.gifts) == 1 and paid.gifts[0].amount == Decimal("0.5")
    assert paid.lines[1].reserved == 1 and paid.lines[0].maker_charge == Decimal("0.5")


def test_persistence_applies_only_to_lost_margin_and_history_changes_priority() -> None:
    old = [Observation(1, 1, 0, 0, Decimal(0), 1, 1, 0, 0),
           Observation(1, 0, 0, 0, Decimal(0), 1, 1, 0, 1)]
    outlook = Outlook([1, 1], [old], 4, 1, Decimal("0.5"), [0, 1])
    term = BookingReserve(horizon=24)
    a, b = [outlook.estimate(term, i, i, 1, False, Decimal("0.1"), Decimal("0.1"), None, 0)
            for i in range(2)]
    assert a.effect(1) == a.immediate < a.effect(6) < a.projected == a.effect(24)
    assert a.persistence > b.persistence
    assert not a.rush_chance and b.rush_chance > 0
    assert ReserveLedger(term).priority(a, 2) < ReserveLedger(term).priority(b, 2)
    rotated = ReserveLedger(term, "ROTATE")
    assert rotated.priority(a, 2) > rotated.priority(b, 2)
    assert a.effect(0) == 0


def test_paired_replay_has_one_intervention_and_no_future_failure_leakage() -> None:
    report = compare_joint(spec())
    stress = report.forecast_stress
    assert stress and stress.pool and stress.issued.economics and stress.issued.economics.funding
    pool = stress.issued.economics.funding.pool
    assert pool and pool.deposited == pool.spent + pool.closing
    assert pool.rescued and pool.shortage_months
    assert stress.pool.no_pool.economics and stress.pool.no_pool.economics.funding
    empty = stress.pool.no_pool.economics.funding.pool
    assert empty and not empty.spent and not empty.deposited
    impact = stress.pool.cancellation
    assert len(impact) == 12 and impact[0].month == 8 and impact[-1].months == 12
    row = report.trials[-1].timeline[7].incident
    assert row and row.economics and row.economics.funding and row.economics.funding.pool
    decisions = row.economics.funding.pool.claims
    assert sum(c.projected for c in decisions if c.paid) == impact[-1].estimated
    other = compare_joint(spec(holds=[dict(start=8, months=1)]))
    assert report.trials[-1].timeline[:8] == other.trials[-1].timeline[:8]


def test_no_contributors_no_fund_and_no_estimated_intervention() -> None:
    stress = compare_joint(spec(contributors=None)).forecast_stress
    assert stress and stress.pool and not stress.pool.cancellation
    assert stress.issued == stress.pool.no_pool


def test_cli_separates_direct_and_reserve_consents(monkeypatch: pytest.MonkeyPatch) -> None:
    from cooperative_clearing import cli
    from cooperative_clearing.modules.clearing.stress import simulation

    captured: dict[str, object] = {}

    def options(**values: object) -> dict[str, object]:
        captured.update(values)
        return {}

    monkeypatch.setattr(simulation, "run_stress", options)
    monkeypatch.setattr(sys, "argv", [
        "coopctl", "stress-clearing", "--booking-reserve", "--pool-payout-bps", "0",
        "--maker-deposit", "1", "2", "6", "1", "12", "--booking-hold", "5", "3", "9000",
        "--buyer-pledge", "11", "1", "4", "3", "8", "--pool-bps", "9000",
    ])
    cli.main()
    assert captured["sharing_options"] == {"pool_bps": 9000}
    assert captured["demand_options"] == {"priority": {
        "forecast": {"revision": {"selection": {"stability": {"contingency": {"economics": {
            "funding": {
                "pool": {"payout_bps": 0, "holds": [dict(start=5, months=3, blocked_bps=9000)],
                         "contributors": [dict(role="maker", line=1, monthly=2, limit=6,
                                               start=1, through=12)]},
                "pledges": [dict(role="buyer", line=11, monthly=1, limit=4, start=3, through=8)],
            }
        }}}}}}
    }}
