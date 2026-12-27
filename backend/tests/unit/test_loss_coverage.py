"""One net loss, signed caps and alternative coverage orders."""

from dataclasses import replace
from decimal import Decimal as D
from itertools import permutations, product

import pytest

from cooperative_clearing.modules.risk.domain.loss_coverage import (
    Layer,
    LossSource,
    compare_coverage,
)
from cooperative_clearing.modules.risk.domain.types import MAX_AMOUNT, FaultClass
from cooperative_clearing.shared.domain.errors import DomainError

ROLE = LossSource("role", Layer.ROLE, D(90), role_loss=D(60))
DEBTOR = LossSource("self", Layer.DEBTOR, D(30))
SURETY = LossSource("surety", Layer.SURETY, D(80))


def test_three_orders_compare_the_same_net_loss_without_pooling_aid() -> None:
    plan = compare_coverage(D(120), [SURETY, DEBTOR, ROLE], returned=D(20), scale=2)
    role_first, guarantees_first, shared = plan.scenarios
    assert role_first.amounts == {"role": 60, "self": 30, "surety": 10}
    assert guarantees_first.amounts == {"role": 0, "self": 30, "surety": 70}
    assert shared.amounts == {"role": D("35.29"), "self": D("17.65"), "surety": D("47.06")}
    for scenario in plan.scenarios:
        assert scenario.uncovered == 0
        assert scenario.role + scenario.debtor + scenario.surety == plan.net == 100


def test_causation_and_fault_are_specific_to_each_source() -> None:
    for role in (
        replace(ROLE, role_loss=None),
        replace(ROLE, fault=FaultClass.GOOD_FAITH_ERROR),
        replace(ROLE, fault=FaultClass.FORCE_MAJEURE),
    ):
        plan = compare_coverage(D(100), [role, SURETY])
        assert plan.limits["role"] == 0
        assert plan.scenarios[0].uncovered == 20
    crisis = compare_coverage(
        D(100), [replace(s, fault=FaultClass.FORCE_MAJEURE) for s in (ROLE, DEBTOR, SURETY)]
    )
    assert all(s.uncovered == 100 for s in crisis.scenarios)


def test_one_unresolved_appeal_prevents_passing_the_loss_downstream() -> None:
    plan = compare_coverage(D(100), [replace(ROLE, final=False), SURETY])
    assert plan.waiting
    assert all(s.uncovered == 100 and sum(s.amounts.values()) == 0 for s in plan.scenarios)


def test_capped_ratio_is_floored_and_ties_use_stable_ids() -> None:
    claims = [replace(SURETY, key=k, ratio=D("0.5")) for k in ("b", "a", "c")]
    for order in permutations(claims):
        plan = compare_coverage(D("0.05"), order, scale=2)
        assert plan.limits["b"] == D("0.02")
        assert plan.scenarios[0].amounts == {"a": D("0.02"), "b": D("0.02"), "c": D("0.01")}


def test_priorities_require_actual_settlement_before_the_next_layer() -> None:
    plan = compare_coverage(D(100), [DEBTOR, SURETY, ROLE])
    assert plan.next_amounts({}, {}) == {"role": 60}
    assert plan.next_amounts({}, {"role": D(60)}) == {}
    assert plan.next_amounts({"role": D(60)}, {}) == {"self": 30}
    assert plan.next_amounts({"role": D(60), "self": D(30)}, {}) == {"surety": 10}
    with pytest.raises(DomainError, match="SHARED_LOSS_REVIEW"):
        plan.next_amounts({"self": D(30)}, {})
    with pytest.raises(DomainError, match="SHARED_LOSS_REVIEW"):
        plan.next_amounts({}, {"role": D(61)})


def test_all_small_losses_match_independent_exhaustion_and_rounding_bounds() -> None:
    # 625 portfolios, every loss up to (and just above) their maximum possible sum.
    for role, debtor, a, b in product(range(5), repeat=4):
        caps = {"role": role, "self": debtor, "a": a, "b": b}
        sources = [
            replace(ROLE, capacity=D(role)),
            replace(DEBTOR, capacity=D(debtor)),
            replace(SURETY, key="a", capacity=D(a)),
            replace(SURETY, key="b", capacity=D(b)),
        ]
        total = sum(caps.values())
        for loss in range(18):
            plan = compare_coverage(D(loss), sources, scale=0)
            primary, secondary, pooled = plan.scenarios
            for row in plan.scenarios:
                assert sum(row.amounts.values()) == min(loss, total)
                assert row.uncovered == max(0, loss - total)
                assert all(0 <= row.amounts[k] <= cap for k, cap in caps.items())
            assert primary.role == min(loss, role)
            assert primary.debtor == min(max(0, loss - role), debtor)
            assert secondary.debtor == min(loss, debtor)
            assert secondary.surety == min(max(0, loss - debtor), a + b)
            # A largest-remainder share differs from its exact quota by less than one step.
            # Each contract covers at most 100% of the net loss, even if it reserves more.
            limits = {key: min(cap, loss) for key, cap in caps.items()}
            assert plan.limits == limits
            weight = sum(limits.values())
            if weight:
                for key, limit in limits.items():
                    assert abs(pooled.amounts[key] * weight - min(loss, total) * limit) < weight
            pair = limits["a"] + limits["b"]
            if pair:
                for row in (primary, secondary):
                    assert abs(row.amounts["a"] * pair - row.surety * limits["a"]) < pair


def test_two_sureties_can_accept_in_either_order_without_reusing_a_hold() -> None:
    a = replace(SURETY, key="a", capacity=D(50))
    b = replace(SURETY, key="b", capacity=D(30))
    plan = compare_coverage(D(100), [b, DEBTOR, ROLE, a], scale=2)
    before = {"role": D(60), "self": D(30)}
    assert plan.next_amounts(before, {"b": D("3.75")}) == {"a": D("6.25")}
    # Voiding the hold releases only its original share.
    assert plan.next_amounts(before, {}) == {"a": D("6.25"), "b": D("3.75")}
    assert plan.next_amounts({**before, "b": D("3.75")}, {"a": D("6.25")}) == {}
    for stale in ({"role": D(60)}, {"unrelated": D(1)}):
        with pytest.raises(DomainError, match="SHARED_LOSS_REVIEW"):
            plan.next_amounts(before, stale)


def test_no_money_is_lost_at_38_digits() -> None:
    plan = compare_coverage(MAX_AMOUNT, [replace(SURETY, capacity=MAX_AMOUNT)])
    assert plan.scenarios[0].surety == MAX_AMOUNT
    assert plan.scenarios[0].uncovered == 0
    assert compare_coverage(D(100), []).scenarios[0].uncovered == 100
    assert compare_coverage(D(10), [ROLE], returned=D(10)).next_amounts({}, {}) == {}


def test_duplicate_sources_excess_returns_and_fractional_units_fail_closed() -> None:
    for sources, returned in (([ROLE, ROLE], "0"), ([ROLE], "21"), ([ROLE], "0.001")):
        with pytest.raises(DomainError):
            compare_coverage(D("20"), sources, returned=D(returned), scale=2)


def test_role_finding_belongs_to_the_named_assignment_and_bounded_loss() -> None:
    from uuid import uuid4

    from cooperative_clearing.modules.risk.application.coverage import role_bound

    role = uuid4()
    proof = {"role_assignment_id": str(role), "role_loss": "7.125"}
    assert role_bound(role, proof) == D("7.125")
    assert role_bound(role, {}) is None
    assert role_bound(None, proof) is None
    with pytest.raises(DomainError, match="SHARED_LOSS_REVIEW"):
        role_bound(uuid4(), proof)
    for bad in ("NaN", "-1", "5.001e10", 0.5):
        with pytest.raises(DomainError):
            role_bound(role, {**proof, "role_loss": bad})


def test_matched_successive_incidents_preserve_balances_and_show_tradeoffs() -> None:
    from cooperative_clearing.modules.clearing.stress.coverage import stress_coverage

    report = stress_coverage(42, 100)
    assert report == stress_coverage(42, 100)
    assert report["draws"] == 100
    assert len(report["examples"]) >= 6
    role, guarantee, mixed = report["repeat"]
    assert role["role_only_gap"] > mixed["role_only_gap"] > guarantee["role_only_gap"]
    assert role["surety_only_gap"] < mixed["surety_only_gap"] < guarantee["surety_only_gap"]
    for row in report["repeat"]:
        assert row["role"] + row["debtor"] + row["surety"] + row["gap"] == report["first_loss"]
        assert row["gap"] == role["gap"]
        assert row["role_only_short"] <= 100
        assert row["surety_only_short"] <= 100
