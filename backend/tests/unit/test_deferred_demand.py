"""A waiting order cannot turn into two deliveries, cash, or spare capacity."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.risk.domain.deferred_demand import DemandBook, DemandPolicy


def test_fifo_partial_deadline_reactivation_and_final_loss() -> None:
    book = DemandBook(DemandPolicy(wait_months=2, recovery_months=1), 1)
    a = book.close([5], [1], 0)
    assert (a.immediate, a.deferred, a.pending, a.expired) == (1, 4, 4, 0)
    b = book.close([1], [2], 0)
    assert (b.delayed, b.immediate, b.pending, b.expired, b.wait_sum) == (2, 0, 3, 0, 2)
    c = book.close([0], [1], 0)
    assert (c.delayed, c.expired, c.pending, c.recoverable, c.lost) == (1, 1, 1, 1, 0)
    assert c.max_wait == 2 and book.offers() == [2]
    d = book.close([0], [2], 0)
    assert (d.delayed, d.recovered, d.lost, d.pending, d.recoverable) == (1, 1, 0, 0, 0)
    assert d.max_wait == 3 and book.offers() == [0]
    with pytest.raises(ValueError):
        book.close([0], [1], 0)
    report = book.audit(0)
    assert report.totals.arrivals == 6 and report.totals.wait_sum == 9
    assert report.totals.max_wait == 3 and report.buyers[0].wait_sum == report.totals.wait_sum


def test_new_demand_precedes_lapsed_and_each_buyer_has_own_deadline() -> None:
    book = DemandBook(DemandPolicy(buyer_waits=[0, 2], recovery_months=1), 2)
    a = book.close([2, 2], [0, 0], 0)
    assert (a.expired, a.pending, a.recoverable) == (2, 2, 2)
    b = book.close([1, 1], [2, 0], 0)
    assert (b.immediate, b.recovered, b.lost, b.pending) == (1, 1, 1, 3)
    assert book.offers() == [0, 3]
    c = book.close([0, 0], [0, 0], 0)
    assert (c.expired, c.recoverable, c.pending) == (2, 2, 1)
    d = book.close([0, 0], [0, 1], 0)
    assert d.delayed == 1 and d.lost == 2 and book.offers() == [0, 0]
    assert book.audit(0).totals.lost == 3


def test_zero_tolerance_and_zero_recovery_and_cost_are_exact() -> None:
    book = DemandBook(DemandPolicy(wait_months=0, recovery_months=0, reserve_cost_bps=7), 1)
    first = book.close([3], [1], 0)
    assert first.expired == first.lost == 2 and first.pending == first.recoverable == 0
    assert book.close([1], [1], 1).cost == Decimal("0.0007")
    final = book.close([1], [0], 12)
    assert final.lost == 1
    audit = book.audit(3)
    assert audit.totals.frozen == 13 and audit.totals.cost == Decimal("0.0091")
    assert audit.net_margin == Decimal("2.9909")


@pytest.mark.parametrize(
    "invalid",
    [
        {"wait_months": 13},
        {"recovery_months": -1},
        {"reserve_cost_bps": 10001},
        {"buyer_waits": [True]},
        {"wait_months": 2.5},
        {"other": 1},
    ],
)
def test_policy_rejects_invalid_parameters(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        DemandPolicy.model_validate(invalid)


def test_ordinary_jobs_keep_their_inputs_and_retries_only_use_leftovers() -> None:
    from cooperative_clearing.modules.risk.domain.redistribution import (
        Allocation,
        Job,
        Link,
        Position,
        Terms,
        optimize,
    )

    t = Terms(10, 4, 2, 1, 1, 2)
    jobs = [Job("a", "x", 0), Job("b", "y", 1)]
    links = [Link("m", k, False, True) for k in ("a", "b")]
    people = {
        "a": Position(0),
        "b": Position(0),
        "m": Position(14, capacity=2),
        "x": Position(30),
        "y": Position(10),
    }

    def execute(stock: int) -> Allocation:
        return optimize(t, people, jobs, stock, links, additional={"a": 3, "b": 1})

    assert [(m.buyer, m.lots) for m in execute(1).moves] == [("y", 1)]
    run = execute(3)
    assert [(m.buyer, m.lots) for m in run.moves] == [("y", 1), ("x", 1)]
    assert run.spot == 2 and run.changes["m"].spent == 14
    people["m"] = Position(7, capacity=2)
    assert execute(3).filled == 1


def test_demand_replay_and_no_lookahead() -> None:
    from cooperative_clearing.modules.clearing.stress.insurance import Shock, _tape
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, replay

    spec = JointExperiment.model_validate({"months": 24, "seed": 42, "demand": {}})
    tape = _tape(spec)
    report = replay(spec, tape)
    assert len(report.trials) == 10
    assert report.trials[-1].mode == "RECOVERY"
    for path in report.trials:
        assert path.demand and path.audit and path.audit.sharing
        a = path.demand.totals
        assert len(path.demand.buyers) == 12
        assert a.arrivals == 24 * 36 == path.produced + a.pending + a.lost + a.recoverable
        assert a.immediate + a.delayed + a.recovered == path.produced
        assert a.expired == a.recovered + a.lost + a.recoverable
        assert path.demand.net_margin == path.audit.sharing.margin - a.cost
        assert not a.recovered or path.mode.startswith("RECOVERY")
        opening = 0
        for m in path.timeline:
            assert m.demand and m.routing
            assert m.produced <= 36 and m.demand.frozen == opening
            assert (
                m.produced - m.demand.additional + m.finance_gap + m.buy_gap + m.material_gap == 36
            )
            assert m.demand.cost == Decimal(opening) / 100
            opening = m.routing.sharing.balance if m.routing.sharing else 0
    tape[15] = [Shock(i, 150, 0, True) for i in range(4)]
    after = replay(spec, tape)
    assert report.trials[-1].timeline[:15] == after.trials[-1].timeline[:15]
    assert report.trials[-1].timeline[15].demand == after.trials[-1].timeline[15].demand


def test_no_automatic_extension_or_fictional_debit() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    base = {"months": 12, "seed": 102}
    spec = JointExperiment.model_validate(
        {**base, "demand": {"wait_months": 0, "recovery_months": 0}}
    )
    fixed = compare_joint(spec).trials[-3]
    repeated = compare_joint(spec).trials[-1]
    assert fixed.timeline == repeated.timeline
    assert repeated.demand and repeated.demand.totals.lost == 12 * 36 - repeated.produced
    with pytest.raises(ValidationError):
        JointExperiment.model_validate({"demand": {"buyer_waits": [1, 2]}})
    old = compare_joint(
        JointExperiment.model_validate({**base, "routing": {"sharing": {"adaptive": {}}}})
    )
    assert len(old.trials) == 8 and old.recommended == "BALANCED" and old.trials[-1].demand is None


def test_waiting_customers_precede_winback_even_when_sorted_last() -> None:
    from cooperative_clearing.modules.risk.domain.redistribution import (
        Job,
        Link,
        Position,
        Terms,
        optimize,
    )

    jobs = [Job("a", "x", 0), Job("b", "y", 0)]
    people = {
        "a": Position(0),
        "b": Position(0),
        "m": Position(14, capacity=2),
        "x": Position(30),
        "y": Position(10),
    }
    run = optimize(
        Terms(10, 4, 2, 1, 1, 2),
        people,
        jobs,
        1,
        [Link("m", k, False, True) for k in ("a", "b")],
        additional={"b": 1},
        reorders={"a": 1},
    )
    assert [(m.buyer, m.lots) for m in run.moves] == [("y", 1)]


def test_recovery_cli_and_documented_controls(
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
            "--track-demand",
            "--insurance-months",
            "12",
            "--wait-months",
            "4",
            "--recovery-months",
            "2",
            "--reserve-cost-bps",
            "150",
        ],
    )
    main()
    report = json.loads(capsys.readouterr().out)["joint_crisis"]
    assert report["experiment"]["demand"] == {
        "wait_months": 4,
        "recovery_months": 2,
        "reserve_cost_bps": 150,
    }
    assert report["trials"][-1]["demand"]["totals"]["arrivals"] == 432


def test_opportunity_cost_is_not_a_debit_and_can_veto_an_uneconomic_plan() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    def trial(rate: int) -> JointExperiment:
        return JointExperiment.model_validate(
            {
                "months": 24,
                "routing": {"sharing": {"reserve_lots": 12}},
                "demand": {
                    "reserve_cost_bps": rate,
                    "buyer_waits": [0, 1, 2] * 4,
                    "quiet_every": 4,
                },
            }
        )

    free = compare_joint(trial(0)).trials[-1]
    costly = compare_joint(trial(10000)).trials[-1]
    assert costly.demand and costly.demand.totals.cost == costly.demand.totals.frozen > 0
    assert free.demand and free.demand.totals.cost == 0
    assert costly.audit == free.audit and costly.produced == free.produced
    assert all(
        (a.cash, a.wallet, a.premium) == (b.cash, b.wallet, b.premium)
        for a, b in zip(costly.timeline, free.timeline, strict=True)
    )
    assert costly.objections and "COST" in costly.objections
    assert "COST" not in (free.objections or [])


def test_slack_capacity_can_restore_actual_orders_without_inventing_sales() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment.model_validate(
        {
            "months": 24,
            "income": 24,
            "cash": 120,
            "seed": 42,
            "demand": {"quiet_every": 4, "wait_months": 0, "recovery_months": 3},
        }
    )
    ordinary, retry = compare_joint(spec).trials[-3::2]
    assert retry.demand and ordinary.demand
    a = retry.demand.totals
    assert a.arrivals == (18 * 3 + 6) * 12 and a.recovered > 0
    assert a.additional == a.recovered and not ordinary.demand.totals.recovered
    assert a.arrivals == retry.produced + a.lost + a.recoverable
    for month in retry.timeline:
        assert month.demand and month.produced <= 36
        assert month.demand.arrivals == (12 if month.month % 4 == 0 else 36)
        assert (
            month.produced
            - month.demand.additional
            + month.buy_gap
            + month.finance_gap
            + month.material_gap
            == month.demand.arrivals
        )


def test_residual_search_proves_the_result_on_the_dense_retry_calendar() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment.model_validate(
        {"seed": 41, "demand": {"quiet_every": 4, "wait_months": 0, "recovery_months": 3}}
    )
    comparison = compare_joint(spec)
    for trial in comparison.trials[-2:]:
        assert trial.audit and trial.audit.unfinished == 0
