"""Shared inventory, conditional pricing and contributions use the same limited cash."""

from decimal import Decimal as D
from uuid import UUID

import pytest

from cooperative_clearing.modules.clearing.stress.insurance import Shock
from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    compare_joint,
    replay,
)
from cooperative_clearing.modules.risk.domain.coordination import (
    CoordinationPlan,
    CoordinationRequest,
    Market,
    Offer,
    coordinate,
    replenish,
)
from cooperative_clearing.modules.risk.domain.premiums import FundingPlan, PremiumLine
from cooperative_clearing.shared.domain.errors import DomainError


def test_discount_only_unlocks_extra_batches_and_uses_real_margin() -> None:
    market = Market(10, 4, 2, 2000)
    orders = [Offer(3, 28, 18, 0), Offer(3, 30, 18, 0)]
    first, second = market.sell(orders, 5)
    assert (first.sold, first.discount, second.sold) == (2, 0, 3)
    first, second = market.sell(orders, 6)
    assert (first.sold, first.discount, first.revenue, first.cost) == (3, 2, 28, 18)
    assert not second.discount
    # Do not discount the two sales a buyer was already able to fund.
    assert market.sell([Offer(3, 25, 18, 0)], 3)[0].sold == 2
    assert market.sell([Offer(2, 18, 5, 0)], 2)[0].sold == 0
    assert market.sell([Offer(2, 18, 4, 2)], 0)[0].cost == 4
    assert market.sell([Offer(2, 18, 4, 2)], 0)[0].used == 2
    assert market.sell([Offer(2, 18, 12, 2)], 2)[0].used == 0


def test_no_prepayment_with_cash_needed_for_a_sudden_invoice() -> None:
    spec = JointExperiment.model_validate(
        {"months": 12, "cash": 60, "wallet": 0, "income": 10, "coordination": {}}
    )
    trial = replay(spec, [[] for _ in range(12)]).trials[-1]
    first = trial.timeline[0]
    assert first.coordination and first.coordination.bought == 0
    assert first.stock == 12


def test_fund_pressure_limits_prepayment_and_uses_surplus_on_confirmed_sales() -> None:
    from cooperative_clearing.modules.risk.domain.coordination import storage_limit

    assert storage_limit(12, 65, 260) == 3
    assert storage_limit(12, 0, 0) == 12
    assert storage_limit(12, 0, 1) == 0
    market = Market(10, 4, 2, 2000)
    assert market.sell([Offer(3, 30, 18, 3)], 10, hold=1)[0].used == 2
    assert market.sell([Offer(3, 0, 18, 3)], 10, hold=1)[0].used == 0


def test_stock_is_limited_by_payable_demand_warehouse_and_unsold_material() -> None:
    assert replenish([2, 3], [0, 0], supply=3, stock=8, storage=4) == [1, 1]
    assert replenish([2, 3], [1, 1], supply=0, stock=9, storage=3) == [0, 1]
    assert sum(replenish([2, 3], [1, 1], supply=0, stock=1, storage=6)) == 1
    assert replenish([2, 3], [1, 1], supply=3, stock=2, storage=6) == [0, 0]


A, B, C = [str(UUID(int=i)) for i in range(1, 4)]


def _fund() -> FundingPlan:
    return FundingPlan(
        "SHORT",
        D(4),
        D(20),
        D(24),
        D(24),
        D(0),
        D(0),
        D(24),
        D(0),
        0,
        10000,
        [
            PremiumLine(k, D(1), D(n), D(0), D(n), D(8), None)
            for k, n in [(A, 28), (B, 30), (C, 30)]
        ],
    )


def test_voluntary_stock_cannot_displace_affordable_pending_claims() -> None:
    from dataclasses import replace

    budget = replace(
        _fund(),
        members=_fund().members[:2],
        proposed=D(38),
        shortfall=D(38),
        outstanding=D(38),
        required=D(38),
        shock=D(0),
    )
    request = CoordinationRequest.model_validate(
        dict(
            price="10",
            raw="4",
            wage="2",
            stock=4,
            supply=0,
            storage=3,
            orders=[dict(producer_id=B, buyer_id=A, lots=1)],
        )
    )
    plan = coordinate(budget, request, 0, 0)
    assert plan.proposed == plan.urgent == 38
    assert plan.bought == 0


def test_live_plan_reuses_no_cash_and_preserves_urgent_part_even_at_zero_output() -> None:
    args = dict(
        price="10",
        raw="4",
        wage="2",
        stock=0,
        supply=0,
        storage=3,
        discount_bps=2000,
        pace_bps=10000,
        orders=[dict(producer_id=B, buyer_id=A, lots=3, owned=0)],
    )

    def run(**kwargs: object) -> CoordinationPlan:
        return coordinate(_fund(), CoordinationRequest.model_validate({**args, **kwargs}), 0, 0)

    empty = run()
    assert empty.proposed == empty.urgent == 4 and empty.deferred == 20
    plan = run(stock=3)
    assert plan.produced == 3 and plan.discount == 2 and plan.proposed == 24
    buyer, seller, other = plan.members
    assert buyer.spend == 28 and buyer.premium == 0
    assert seller.spend == 18 and seller.premium == other.premium == 12
    assert plan.bought == 0  # exhausted buyer cannot finance another order
    again = run(stock=6, orders=[dict(producer_id=B, buyer_id=A, lots=1, owned=0)])
    assert again.bought == 1 and again.members[1].spend == 10
    assert again.members[0].next_order == 10
    assert again.members[1].next_order == 2
    assert again.members[0].premium <= 8
    with pytest.raises(DomainError):
        run(orders=[dict(producer_id=B, buyer_id=str(UUID(int=7)), lots=1, owned=0)])
    with pytest.raises(DomainError):
        run(price="4")


def test_same_member_buys_and_produces_without_reusing_cash_or_receipts() -> None:
    request = CoordinationRequest.model_validate(
        {
            "price": "10.01",
            "raw": "4.00",
            "wage": "2.03",
            "stock": 5,
            "supply": 1,
            "orders": [
                {"producer_id": B, "buyer_id": A, "lots": 2},
                {"producer_id": C, "buyer_id": B, "lots": 1},
            ],
        }
    )
    result = coordinate(_fund(), request, 2500, 2)
    assert result.produced == 3 and result.stock == 2
    both = result.members[1]
    assert both.spend == D("22.07") and both.buffer == D("5.52")
    assert both.premium == D("2.41") and both.free == 0
    for before, after in zip(_fund().members, result.members, strict=True):
        assert (
            before.spare
            == after.spend + after.next_order + after.buffer + after.premium + after.free
        )
    for bad in (
        [request.orders[0]] * 2,
        [request.orders[0].model_copy(update={"buyer_id": UUID(B)})],
    ):
        with pytest.raises(DomainError):
            coordinate(_fund(), request.model_copy(update={"orders": bad}), 2500, 2)


def test_joint_coordination_matches_prior_when_disabled_and_conserves_every_balance() -> None:
    old = compare_joint(JointExperiment())
    disabled = compare_joint(
        JointExperiment.model_validate(
            {"coordination": {"storage": 0, "discount_bps": 0, "pace_bps": 0}}
        )
    )
    assert disabled.trials[:4] == old.trials
    for control, new in zip(old.trials[2:], disabled.trials[4:], strict=True):
        assert [m.produced for m in control.timeline] == [m.produced for m in new.timeline]
        assert control.premium == new.premium and control.uncovered == new.uncovered
    spec = JointExperiment.model_validate({"coordination": {}})
    report = compare_joint(spec)
    assert report.trials[:4] == old.trials
    assert [t.mode for t in report.trials[4:]] == ["COORDINATED_CONTROL", "COORDINATED"]
    current = report.trials[-1]
    assert any(r.coordination and r.coordination.bought for r in current.timeline)
    assert any(r.coordination and r.coordination.discount for r in current.timeline)
    assert any(r.coordination and r.coordination.deferred for r in current.timeline)
    for trial in report.trials[4:]:
        cash, wallet = 12 * spec.cash, 12 * spec.wallet
        raw = owned = 0
        fund = spec.initial
        for m in trial.timeline:
            c = m.coordination
            assert c and spec.coordination
            owned += c.bought - c.used
            raw += m.delivered - (m.produced - c.used) - c.bought
            cash += 4 * m.produced + 4 * (c.used - c.bought) - c.discount - m.premium - m.rebuilt
            wallet += m.income - 8 * m.produced + c.discount
            fund += m.premium - m.indemnity
            assert 0 <= raw == m.stock <= 36 and 0 <= owned == c.owned <= spec.coordination.storage
            assert 0 <= cash == m.cash and 0 <= wallet == m.wallet and 0 <= fund == m.balance
            assert 0 <= c.urgent <= m.premium <= m.premium + c.deferred <= spec.premium
            assert m.produced + m.buy_gap + m.finance_gap + m.material_gap == 36
            assert m.joint == bool(m.buy_gap and m.material_gap and m.unpaid)
    assert not report.trials[-2].premium


def test_future_shocks_cannot_drive_current_decisions() -> None:
    spec = JointExperiment.model_validate({"months": 12, "coordination": {}})
    tape: list[list[Shock]] = [[] for _ in range(12)]
    before = replay(spec, tape).trials[-1]
    tape[3] = [Shock(i, 180, 0, True) for i in range(4)]
    after = replay(spec, tape).trials[-1]
    assert before.timeline[:3] == after.timeline[:3]
    assert before.timeline[3].coordination == after.timeline[3].coordination
    assert before.timeline[3].premium == after.timeline[3].premium
    assert before.timeline[4].delivered > after.timeline[4].delivered


def test_coordination_cli(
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
            "--coordinated",
            "--insurance-months",
            "12",
            "--storage",
            "2",
            "--discount-bps",
            "1500",
            "--pace-bps",
            "9000",
        ],
    )
    main()
    result = json.loads(capsys.readouterr().out)["joint_crisis"]
    assert result["experiment"]["coordination"] == {
        "storage": 2,
        "discount_bps": 1500,
        "pace_bps": 9000,
    }
    assert len(result["trials"]) == 6
    assert "coordination" not in result["trials"][3]["timeline"][0]
    assert all(m["coordination"]["owned"] <= 2 for m in result["trials"][-1]["timeline"])


def test_redistribution_preview_protects_next_order_and_personal_budget() -> None:
    from cooperative_clearing.modules.risk.domain.routing_plan import (
        RoutingPlan,
        RoutingRequest,
        redistribute,
    )

    owner = {"member_id": C, "idle_stock": 1, "release": 1, "loss_limit": "1"}
    link = {"source_id": C, "producer_id": B, "transfer": True}
    order = {"producer_id": B, "buyer_id": A, "lots": 1}
    data = dict(
        price=10,
        wage=2,
        raw=4,
        storage=4,
        stock=0,
        supply=0,
        transfer_price=2,
        storage_cost=1,
        freight=1,
        orders=[order],
        sources=[owner],
        links=[link],
    )

    def run(**changes: object) -> RoutingPlan:
        return redistribute(_fund(), RoutingRequest.model_validate({**data, **changes}), 500, 2)

    preview = run()
    assert preview.produced == preview.transferred == preview.filled == 1
    assert preview.baseline.produced == preview.storage == 0
    assert preview.storage_before == 1
    row = next(m for m in preview.members if m.member_id == C)
    assert row.loss == row.limit == 1 and row.delta == -1
    for m in preview.members:
        b = next(b for b in preview.baseline.members if b.member_id == m.member_id)
        assert 0 <= m.free_after <= b.free - m.spent - m.paid
    shared = run(sharing={"pool_bps": 10000, "reserve_lots": 0, "protect_bps": 0})
    balanced = run(sharing={"pool_bps": 10000, "protect_bps": 0, "adaptive": {}})
    assert balanced.dynamic and balanced.dynamic.target == 1
    assert balanced.sharing and balanced.sharing.paid == 1 and balanced.sharing.balance == 1
    assert balanced.dynamic.insurance <= balanced.dynamic.premium_room
    assert shared.filled == 1 and shared.sharing and shared.sharing.margin == 3
    assert shared.sharing.paid == 1 and shared.sharing.dividends == 2
    donor = next(m for m in shared.members if m.member_id == C)
    assert (
        donor.sharing and donor.sharing.compensation == 1 and donor.delta + donor.sharing.net >= 0
    )
    assert sum(m.sharing.net for m in shared.members if m.sharing) == 0
    assert run(sharing={"pool_bps": 10000}, sources=[{**owner, "loss_limit": 0}]).filled == 0
    zero = run(sources=[{**owner, "loss_limit": 0}])
    assert zero.filled == 0 and zero.unrestricted == 1
    assert not run(links=[]).filled
    locked = run(
        sources=[{**owner, "idle_stock": 0}],
        orders=[order, {**order, "owned": 2, "producer_id": C, "buyer_id": B}],
    )
    assert next(m for m in locked.members if m.member_id == C).locked == 1
    assert not locked.filled
    invalid: tuple[dict[str, object], ...] = (
        {"links": [link, link]},
        {"sources": [owner, owner]},
        {"links": [{**link, "source_id": A}]},
        {"storage": 0},
        {"transfer_price": "0.001"},
        {"orders": [{**order, "producer_id": C}]},
    )
    for changes in invalid:
        with pytest.raises(DomainError):
            run(**changes)


def test_routing_cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import json
    import sys

    from cooperative_clearing.cli import main

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coopctl",
            "stress-clearing",
            "--redistribute",
            "--insurance-months",
            "12",
            "--loss-limit",
            "2",
            "--initial-stock",
            "0",
            "--neighbors",
            "1",
        ],
    )
    main()
    report = json.loads(capsys.readouterr().out)["joint_crisis"]
    args = report["experiment"]["routing"]
    assert (args["loss_limit"], args["initial"], args["neighbors"]) == (2, 0, 1)
    assert report["trials"][-1]["mode"] == "SAFE"
