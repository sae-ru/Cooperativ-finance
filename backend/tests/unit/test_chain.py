"""Local suppliers, earned purchasing power and a failed prepaid order."""

from datetime import date, timedelta
from decimal import Decimal as D
from typing import Any

import pytest

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.cycle import Bid, CycleTerms, Market, Search, evaluate
from cooperative_clearing.shared.domain.errors import DomainError

START = date(2030, 1, 1)
MARKET = Market("mill", "truck", D(6), 2, 3, 5, 2)
BID = Bid("shop", D(2), D(20), D(0), D(60))
SUPPLY = [
    {"member_id": "farm", "capacity": 4, "external": 1, "days": 2, "upstream_price": 2},
    {"member_id": "shop", "capacity": 4, "external": "0.5", "days": 1},
]
CHAIN = {"sources": {"A": SUPPLY}, "wages": {"shop": 2}}
BASE: dict[str, Any] = {
    "materials": [{"code": "A", "unit": "kg", "stock": 4, "price": 4}],
    "restock": {"A": {"price": 4, "limit": 6, "lead_days": 4, "return_bps": 0}},
    "shift": {"code": "mill", "day": 2, "minutes": 30, "rate": 0},
    "job": {"machine": "mill", "day": 2, "minutes": 1, "parts": {"A": 1}, "extra": 3},
    "wear_per_minute": 0,
    "repeat_capacity": 6,
    "advance_bps": 3000,
    "own_limit": 0,
    "line_limit": 0,
    "fee_bps": 0,
}


def run(
    chain: dict[str, Any] | None = CHAIN,
    *,
    cash: dict[str, D] | None = None,
    contracts: list[Payment] | None = None,
    bids: list[Bid] | None = None,
    **terms: Any,
) -> Search:
    spec = CycleTerms.model_validate({**BASE, "chain": chain, **terms})
    return evaluate(
        contracts or [],
        bids or [BID],
        cash or {"shop": D(46)},
        START,
        MARKET,
        spec,
        "bank" if spec.line_limit else None,
        {"A": 0},
    )


def test_income_supports_another_order_only_after_it_is_earned() -> None:
    assert run(None).blocked == {"buyer_cash": 1}
    result = run()
    best = result.best
    assert best and best.next_buyer_gap == 13
    for i, p in enumerate(best.periods):
        local = p.local
        assert local and local.retained == 9 and local.external == 5
        assert p.funds + p.cumulative_external == 46
        assert [(a.member_id, a.paid, a.income, a.external) for a in local.steps] == [
            ("farm", D(8), D(2), D(2)),
            ("shop", D(4), D(3), D(1)),
        ]
        assert [a.arrival for a in local.steps] == [
            START + timedelta(days=28 * i + n) for n in (10, 8)
        ]
        power = local.buyers[0]
        assert power.opening == 46 - 13 * i and power.spent == 20 and power.income == 7
        assert power.legacy_net == 0 and power.closing == 33 - 13 * i
    assert best.closing["shop"] == 7 and best.closing["farm"] == 6 and best.closing["mill"] == 18
    for cash, period in [(19, 1), (45, 3)]:
        failure = run(cash={"shop": D(cash)}).example
        assert failure and failure.period == period
    assert run(require_buffer=True).blocked == {"buyer_buffer": 1}
    assert run(cash={"shop": D(59)}, require_buffer=True).best


def test_worker_income_does_not_override_old_payments_or_capacity() -> None:
    debt = Payment("first", "shop", "worker", START, D(10), True)
    plan = run(cash={"shop": D(56)}, contracts=[debt]).best
    assert plan and plan.periods[0].local and plan.periods[0].local.buyers[0].legacy_net == -10
    assert plan.closing["shop"] == 7 and plan.closing["worker"] == 10
    assert run(cash={"shop": D(25)}, contracts=[debt]).blocked == {"delay": 1}
    for change, reason in [
        ({"capacity": 1}, "stage_capacity"),
        ({"external": 3}, "stage_cost"),
        ({"days": 4}, "stage_lead"),
    ]:
        chain = {**CHAIN, "sources": {"A": [SUPPLY[0], {**SUPPLY[1], **change}]}}
        assert run(chain).blocked == {reason: 1}
    low = [{**BASE["materials"][0], "stock": 0}]
    fast = {"A": {**BASE["restock"]["A"], "lead_days": 1}}
    chain = {"sources": {"A": [{"member_id": "farm", "capacity": 3, "external": 1, "days": 1}]}}
    assert run(chain, materials=low, restock=fast).blocked == {"stage_capacity": 1}


def test_no_synthetic_income_circular_sources_or_hidden_capacity() -> None:
    invalid: list[dict[str, Any]] = [
        {"wages": {"shop": 4}},
        {"wages": {"mill": 1}},
        {"sources": {"X": SUPPLY}},
        {"sources": {"A": [SUPPLY[0], {**SUPPLY[1], "member_id": "farm"}]}},
        {"sources": {"A": [{**SUPPLY[1], "member_id": "mill"}]}},
        {"sources": {"A": [SUPPLY[0]]}},
    ]
    for bad in invalid:
        with pytest.raises(DomainError):
            run(bad)


def test_failed_dispatch_refunds_only_from_real_cash_and_cancels_future_runs() -> None:
    from cooperative_clearing.modules.risk.domain.interruption import Shock, disrupt

    result = run()
    assert result.best
    stopped = disrupt(result, result.best, Shock(period=2))
    assert stopped and stopped.prepaid == 6 and stopped.released == 14
    assert stopped.sales == 20 and stopped.lost_sales == 40
    assert stopped.stock == {"A": 2}  # consumed, but the post-sale refill was cancelled
    assert stopped.refunded == 6 and stopped.refund_due == 0
    assert stopped.external == 7 and stopped.wear == 0
    assert stopped.closing["mill"] == 0 and stopped.closing["shop"] == 37
    assert sum(stopped.closing.values()) + stopped.external == 46
    first = disrupt(result, result.best, Shock(period=1))
    assert first and first.refund_due == 6 and first.refunded == 0 and first.sales == 0
    assert first.closing["shop"] == 44 and first.external == 2
    assert len(first.periods) == 3 and first.periods[-1].refund_due == 6
    assert result.best.closing["shop"] == 7


def test_missing_prepaid_material_has_no_stock_credit_and_supplier_refunds_only_its_cash() -> None:
    from cooperative_clearing.modules.risk.domain.interruption import Shock, disrupt

    result = run()
    assert result.best
    fault = disrupt(result, result.best, Shock(period=1, material="A"))
    assert fault and fault.prepaid == 8 and fault.released == 0
    assert fault.shortage == {"A": 2} and fault.replacement_cost == 8
    assert fault.sales == 20 and fault.lost_sales == 40 and fault.stock == {"A": 2}
    assert fault.refunded == 2 and fault.refund_due == 6
    assert fault.closing["farm"] == 0 and fault.closing["mill"] == 8
    assert fault.closing["shop"] == 33 and fault.external == 5
    assert fault.claims[0].payer == "farm" and fault.claims[0].recipient == "mill"
    with pytest.raises(DomainError):
        disrupt(result, result.best, Shock(period=1, material="unknown"))


def test_failed_sale_keeps_lender_exposure_and_detects_secondary_late_payments() -> None:
    from cooperative_clearing.modules.risk.domain.interruption import Shock, disrupt

    debt = Payment("old", "shop", "next", START + timedelta(days=1), D(13), False)
    # Earlier than delivery. It must also clear on time without the new trade.
    result = run(
        cash={"shop": D(75), "bank": D(4)},
        contracts=[debt],
        advance_bps=1000,
        line_limit=4,
        fee_bps=500,
    )
    assert result.best
    stopped = disrupt(result, result.best, Shock(period=1))
    assert stopped and stopped.loan_due == D("4.20") and stopped.refund_due == 2
    assert stopped.closing["bank"] == 0 and stopped.periods[-1].old_arrears == 0
    assert stopped.released == 18 and stopped.delayed == 0
    later = Payment("transfer", "shop", "next", START + timedelta(days=9), D(3), False)
    path = run(cash={"shop": D(49)}, contracts=[later])
    assert path.best
    fault = disrupt(path, path.best, Shock(period=1, material="A"))
    assert fault and fault.delayed == 0
    # The supplier used its income to refund, so its existing payment now fails.
    supplier_debt = Payment("late", "farm", "next", START + timedelta(days=16), D(2), False)
    case = run(cash={"shop": D(46), "farm": D(1)}, contracts=[supplier_debt])
    assert case.best
    fault = disrupt(case, case.best, Shock(period=1, material="A"))
    assert (
        fault and fault.delayed == 1 and fault.periods[-1].old_arrears == 2 and fault.refunded == 3
    )


def test_matched_shocks_and_income_keep_the_network_books_closed() -> None:
    from cooperative_clearing.modules.clearing.stress.chain import compare_chains
    from cooperative_clearing.modules.clearing.stress.market import generate

    sample = compare_chains(generate(42, 50, 32)[1])
    assert sample["model"] == "chain-v1" and sample["cases"] >= 16
    restored = {
        (row["mode"], row["groups"]): row
        for row in sample["details"]
        if row["regime"] == "protected"
    }
    assert len(restored) * 3 == sample["cases"]
    for case in sample["details"]:
        if case["regime"] == "original":
            protected = restored[case["mode"], case["groups"]]
            assert (
                protected["baseline"] == case["baseline"]
                and protected["opening"] <= case["opening"]
            )
        for name, path in case["paths"].items():
            assert path["funds"] + path["spent"] + path["wear"] == case["opening"]
            assert path["end_arrears"] <= case["baseline"]
            if path["completed"] and name in ("local", "financed"):
                assert len(path["shocks"]) == 6
                for key, s in path["shocks"].items():
                    assert s["prepaid"] == s["refunded"] + s["refund_due"]
                    assert s["funds"] + s["spent"] + s["wear"] == case["opening"]
                    assert s["sales"] + s["lost_sales"] == path["sales"]
                    if key == "goods_1":
                        assert s["sales"] == 0
        assert case["paths"]["external"]["retained"] == 0


def test_proportional_caps_do_not_turn_freight_or_pennies_into_exposure() -> None:
    from cooperative_clearing.modules.risk.domain.interruption import Shock, disrupt

    group = [Bid(name, D(1), D(10), D(1), D(33)) for name in ("z", "a")]
    plan = run(
        None,
        cash={"a": D(33), "z": D(33)},
        bids=group,
        job={**BASE["job"], "extra": 1, "fixed": "0.01"},
        wear_per_minute="0.01",
    )
    assert plan.best and len(plan.best.buyers) == 2
    loss = disrupt(plan, plan.best, Shock(period=1))
    assert loss and loss.wear_gap == D("0.02") and loss.wear == 0
    assert [(c.recipient, c.amount) for c in loss.claims] == [("a", D("1.01")), ("z", D("1.00"))]
    assert loss.released == D("19.99") and loss.closing["truck"] == 0
    assert loss.refund_due == loss.prepaid == D("2.01")
    nopay = run(None, cash={"shop": D(60)}, job={**BASE["job"], "extra": 0})
    assert nopay.best and disrupt(nopay, nopay.best, Shock(period=1)) is None


def test_early_paid_replacement_and_income_survive_failed_delivery() -> None:
    from cooperative_clearing.modules.risk.domain.interruption import Shock, disrupt

    slow = {"A": {**BASE["restock"]["A"], "lead_days": 25}}
    path = run(restock=slow, advance_bps=10000)
    assert path.best
    fault = disrupt(path, path.best, Shock(period=1))
    assert fault and fault.stock == {"A": 4} and fault.external == 5
    assert fault.prepaid == 14 and fault.refund_due == 14 and fault.released == 6
    assert fault.closing["farm"] == 2 and fault.closing["shop"] == 39
    later = disrupt(path, path.best, Shock(period=3, material="A"))
    assert later and later.sales == 60 and later.lost_sales == 0 and later.stock == {"A": 2}
    assert later.shortage == {"A": 2} and later.replacement_cost == 8
    assert fault.replacement_cost == 0 and not fault.shortage


def test_cash_received_after_a_failure_can_service_the_old_refund_later() -> None:
    from cooperative_clearing.modules.risk.domain.interruption import Shock, disrupt

    debt = Payment("old", "other", "mill", START + timedelta(days=31), D(4), False)
    path = run(cash={"shop": D(46), "other": D(4)}, contracts=[debt])
    assert path.best
    fault = disrupt(path, path.best, Shock(period=1))
    assert fault and [p.refund_due for p in fault.periods] == [6, 2, 2]
    assert fault.claims[0].paid == 4 and fault.claims[0].outstanding == 2
    assert fault.closing["shop"] == 48
