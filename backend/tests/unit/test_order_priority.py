"""Current orders, deadlines and secondary uses of the same productive capacity."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.risk.domain.deferred_demand import DemandBook, DemandPolicy
from cooperative_clearing.modules.risk.domain.order_priority import OrderPolicy


def policy(**terms: object) -> DemandPolicy:
    return DemandPolicy.model_validate({"priority": terms, "wait_months": 2, "recovery_months": 2})


def test_current_floor_is_inclusive_and_unserved_urgent_expires_once() -> None:
    rule = policy(new_bps=5000, urgent_lots=1)
    book = DemandBook(rule, 1, prioritize=True)
    first = book.close([3], [0], 0)
    assert first.priority and first.priority.urgent == 1 and first.priority.urgent_filled == 0
    assert (first.expired, first.lost, first.pending, first.recoverable) == (1, 1, 2, 0)
    now = book.close([3], [3], 0)
    assert (now.immediate, now.delayed, now.pending) == (2, 1, 2)
    assert now.priority and now.priority.urgent_filled == 1
    assert now.priority.wait_loss == Decimal("0.75")
    assert now.priority.late_value == Decimal("9.25")
    old = DemandBook(rule, 1)
    old.close([3], [0], 0)
    other = old.close([3], [2], 0)
    assert other.immediate == 0 and other.delayed == 2
    assert other.priority and not other.priority.urgent_filled and other.lost == 1


def test_wait_value_clamped_and_unprofitable_returns_filtered_before_routing() -> None:
    rule = DemandPolicy.model_validate(
        {
            "wait_months": 0,
            "recovery_months": 3,
            "priority": {"urgent_lots": 0, "wait_cost_bps": 2000},
        }
    )
    book = DemandBook(rule, 1, prioritize=True)
    book.close([2], [0], 0)
    assert book.supplemental(0) == (0, 2)
    book.close([1], [0], 0)
    assert book.supplemental(0) == (0, 1)
    now = book.close([1], [2], 0)
    assert now.priority and now.priority.late_value == Decimal("8")
    assert now.recovered == 1 and now.recoverable == 2
    assert rule.priority and rule.priority.value_bps(6) == 0
    assert OrderPolicy(wait_cost_bps=0).value_bps(12) == 10000


def test_scarce_raw_goes_to_funded_urgent_before_discount_and_other_current_orders() -> None:
    from cooperative_clearing.modules.risk.domain.coordination import Market, Offer

    market = Market(10, 4, 2, 2000)
    offers = [Offer(2, 20, 30, 0), Offer(2, 8, 30, 0)]
    assert market.sell(offers, 1)[0].sold == 1
    priority = [(0, 0, 1), (1, 1, 1)]
    result = market.sell(offers, 1, priority=priority)
    assert result[1].sold == 1 and result[1].discount == 2 and result[0].sold == 0
    assert market.sell([offers[0], Offer(2, 7, 30, 0)], 1, priority=priority)[0].sold == 1


def test_routing_prioritises_urgent_and_never_spends_next_order_resources_twice() -> None:
    from cooperative_clearing.modules.risk.domain.redistribution import (
        Job,
        Link,
        Position,
        RoutingPriority,
        Terms,
        optimize,
    )

    t = Terms(10, 4, 2, 1, 1, 2)
    jobs = [Job("a", "x", 1), Job("b", "y", 1)]
    links = [Link("m", k, False, True) for k in ("a", "b")]
    people = {
        "a": Position(0),
        "b": Position(0),
        "m": Position(35, capacity=5),
        "x": Position(20),
        "y": Position(30),
    }
    priority = RoutingPriority({"b": 1}, {"b": 1}, {"a": 1, "b": 1}, {"x": 10, "y": 10}, 1)
    run = optimize(t, people, jobs, 1, links, priority=priority)
    assert run.moves[0].buyer == "y" and run.filled == 1
    entry = RoutingPriority({}, {"b": 1}, {"a": 1, "b": 1}, {}, 0)
    assert optimize(t, people, jobs, 1, links, priority=entry).moves[0].buyer == "y"
    assert (
        optimize(t, people, jobs, 3, links, reorders={"a": 2, "b": 2}, priority=priority).filled
        == 2
    )
    full = optimize(t, people, jobs, 5, links, reorders={"a": 2, "b": 2}, priority=priority)
    assert full.filled == 3 and full.changes["x"].spent == 10 and full.changes["y"].spent == 20


@pytest.mark.parametrize(
    "invalid",
    [
        {"wait_cost_bps": -1},
        {"new_bps": 10001},
        {"urgent_lots": True},
        {"first_months": [0] * 12},
        {"urgent_by_buyer": [4] * 12},
        {"unknown": 1},
    ],
)
def test_invalid_priorities(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        policy(**invalid)


def test_joint_hard_veto_per_buyer_exact_cash_and_no_future_knowledge() -> None:
    from cooperative_clearing.modules.clearing.stress.insurance import Shock, _tape
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, replay

    spec = JointExperiment.model_validate(
        {
            "months": 24,
            "seed": 42,
            "demand": {
                "quiet_every": 4,
                "priority": {"first_months": [1] * 9 + [3, 5, 9], "urgent_by_buyer": [0, 1, 2] * 4},
            },
        }
    )
    tape = _tape(spec)
    result = replay(spec, tape)
    assert [p.mode for p in result.trials[1::2]] == [
        "LOCAL",
        "SAFE",
        "SHARED",
        "BALANCED",
        "RECOVERY",
        "PRIORITY",
        "GUARDED",
    ]
    for t in result.trials:
        assert t.audit and t.demand and t.demand.priority
        a = t.demand
        v = a.priority
        assert v is not None
        assert len(v.buyers) == 12
        assert v.totals.urgent_filled <= v.totals.urgent <= a.totals.arrivals
        assert (
            a.totals.arrivals
            == t.produced + a.totals.pending + a.totals.lost + a.totals.recoverable
        )
        assert v.totals.displaced == sum(b.displaced for b in v.buyers)
        assert (
            v.value
            == 4 * t.produced
            - t.audit.freight
            - t.audit.storage
            - a.totals.cost
            - v.totals.wait_loss
        )
        assert t.objections is not None
        assert ("URGENT" in t.objections) == bool(v.totals.urgent_displaced)
        assert ("ENTRY" in t.objections) == bool(v.totals.first_displaced)
        assert ("DISPLACED" in t.objections) == bool(v.totals.displaced)
        if t.mode == result.recommended:
            assert not t.objections
    final = result.trials[-1]
    assert final.demand and final.demand.priority and final.demand.priority.reference == "PRIORITY"
    assert final.demand.priority.totals.first == 36
    assert final.demand.buyers[11].arrivals == 40
    tape[11] = [Shock(i, 150, 0, True) for i in range(4)]
    changed = replay(spec, tape).trials[-1]
    assert (
        final.timeline[:11] == changed.timeline[:11]
        and final.timeline[11].demand == changed.timeline[11].demand
    )


def test_priority_cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import json
    import sys

    from cooperative_clearing.cli import main

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coopctl",
            "stress-clearing",
            "--prioritize-orders",
            "--urgent-lots",
            "1",
            "--new-order-bps",
            "6000",
            "--wait-cost-bps",
            "500",
            "--first-months",
            *(["1"] * 9),
            "3",
            "5",
            "9",
            "--urgent-by-buyer",
            *(["0", "1", "2"] * 4),
            "--buyer-waits",
            *(["0", "1", "2"] * 4),
            "--insurance-months",
            "12",
        ],
    )
    main()
    r = json.loads(capsys.readouterr().out)["joint_crisis"]
    assert r["experiment"]["demand"]["priority"] == {
        "urgent_lots": 1,
        "new_bps": 6000,
        "wait_cost_bps": 500,
        "urgent_by_buyer": [0, 1, 2] * 4,
        "first_months": [1] * 9 + [3, 5, 9],
    }
    assert r["experiment"]["demand"]["buyer_waits"] == [0, 1, 2] * 4
    assert r["trials"][-1]["mode"] == "GUARDED"


def test_peer_shortfall_cannot_be_masked_by_gains_or_by_a_weak_peer() -> None:
    from cooperative_clearing.modules.risk.domain.order_priority import OrderLedger

    rule = OrderPolicy()
    base = OrderLedger(rule, 10, 6, "LOCAL", None)
    peer = OrderLedger(rule, 10, 6, "LOCAL", base)
    trial = OrderLedger(rule, 10, 6, "PRIORITY", peer, local=base)

    def post(ledger: OrderLedger, counts: list[int]) -> None:
        ledger.close([3, 3], counts, [0, 0], [0, 0])

    post(base, [2, 1])
    post(peer, [1, 2])
    post(trial, [1, 2])
    post(base, [1, 2])
    post(peer, [1, 3])
    post(trial, [2, 2])
    v = trial.audit(7, Decimal(0))
    assert v.totals.displaced == 1 and v.totals.local_shortfall == 1
    assert v.buyers[0].local_shortfall and v.buyers[1].displaced
    assert v.totals.urgent_displaced == 0


def test_first_order_follows_urgent_but_precedes_regular_quota_for_scarce_stock() -> None:
    from cooperative_clearing.modules.risk.domain.coordination import Market, Offer

    policy = OrderPolicy.model_validate({"new_bps": 10000, "first_months": [1, 3] + [1] * 10})
    market = Market(10, 4, 2, 2000)
    offers = [Offer(3, 30, 30, 0)] * 2
    tiers = [policy.tiers(i, 3, 3) for i in range(2)]
    assert [s.sold for s in market.sell(offers, 2, priority=tiers)] == [1, 1]
    assert [s.sold for s in market.sell(offers, 4, priority=tiers)] == [1, 3]
