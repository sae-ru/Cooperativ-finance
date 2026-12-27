"""Cash-backed milestones, conditional acceptance, loss sharing and restart."""

from datetime import date, timedelta
from decimal import Decimal as D
from typing import Any

import pytest

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.cycle import Bid, CycleTerms, Market, Search, evaluate
from cooperative_clearing.modules.risk.domain.interruption import Shock
from cooperative_clearing.modules.risk.domain.restart import Recovery, RestartReport, respond
from cooperative_clearing.shared.domain.errors import DomainError

START = date(2030, 1, 1)
MARKET = Market("mill", "carrier", D(10), 2, 3, 5, 2)
ORDER = Bid("buyer", D(4), D(40), D(2), D(126))
CASH = {"buyer": D(126), "mill": D(27), "bank": D(15), "g1": D(3), "g2": D(5)}
STAGES: dict[str, Any] = {
    "start_bps": 2500,
    "work_bps": 2500,
    "cover_bps": 5000,
    "pledges": {"g1": 3, "g2": 5},
}
BASE: dict[str, Any] = {
    "materials": [{"code": "A", "unit": "kg", "stock": 8, "price": 2}],
    "restock": {"A": {"price": 2, "limit": 4, "lead_days": 4, "return_bps": 0}},
    "shift": {"code": "M", "day": 2, "minutes": 60, "rate": 0},
    "job": {"machine": "M", "day": 2, "minutes": 1, "parts": {"A": 1}, "extra": 4},
    "wear_per_minute": 0,
    "repeat_capacity": 8,
    "advance_bps": 4000,
    "own_limit": 8,
    "line_limit": 0,
    "fee_bps": 0,
    "stages": STAGES,
    "chain": {"sources": {"A": [{"member_id": "farm", "capacity": 4, "days": 2, "external": 1}]}},
}


def solve(
    *,
    cash: dict[str, D] | None = None,
    book: list[Payment] | None = None,
    bids: list[Bid] | None = None,
    market: Market = MARKET,
    **changes: Any,
) -> Search:
    terms = CycleTerms.model_validate({**BASE, **changes})
    return evaluate(
        book or [],
        bids or [ORDER],
        cash or CASH,
        START,
        market,
        terms,
        "bank" if terms.line_limit else None,
        {"A": 0},
    )


def test_protection_requires_real_bridge_funding_and_unused_cover_returns() -> None:
    choice = solve().best
    assert choice
    for p in choice.periods:
        f = p.funding
        assert f and (f.start, f.work, f.held) == (D(4), D(4), D(8))
        assert p.advance == 8 and p.own == 8 and p.draw == 0
        assert f.own_start + f.own_work == p.own and f.draw_start + f.draw_work == p.draw
        assert p.funds + p.cumulative_external + p.cumulative_wear == sum(CASH.values())
    assert choice.closing["g1"] == 3 and choice.closing["g2"] == 5
    assert solve(own_limit=7).blocked == {"finance": 1}
    plan = solve(own_limit=2, line_limit=6, fee_bps=500).best
    assert plan and plan.peak_draw == 6 and plan.financing_fees == D("0.90")
    assert solve(cash={**CASH, "g1": D(2)}).blocked == {"pledge": 1}
    old = Payment("old", "g2", "other", START, D(1), False)
    assert solve(book=[old]).blocked == {"delay": 1}


def test_no_overcommitment_or_manufactured_protection() -> None:
    changes: list[dict[str, Any]] = [
        {"work_bps": 8000},
        {"pledges": {"buyer": 1}},
        {"pledges": {"farm": 5}},
        {"pledges": {}},
        {"pledges": {"g1": "0.001"}},
    ]
    for patch in changes:
        with pytest.raises(DomainError):
            solve(stages={**STAGES, **patch})
    # No production milestone can finance a purchase due before production.
    plan = solve(
        stages={**STAGES, "start_bps": 0, "work_bps": 10000},
        restock={"A": {**BASE["restock"]["A"], "lead_days": 26}},
        own_limit=8,
    ).best
    assert plan and plan.periods[0].funding and plan.periods[0].funding.own_start == 8
    assert plan.periods[0].advance == 16


def test_partial_goods_allocate_real_losses_and_restart_without_double_spending() -> None:

    search = solve()
    assert search.best
    fault = respond(
        search,
        search.best,
        Shock(period=1),
        Recovery(
            accepted_bps=1000, resume=True, repair_days=2, repair_cost=1, immediate_cover=True
        ),
    )
    row = fault.orders[0]
    assert row.accepted == D("0.4") and row.earned == 4 and row.prepaid == 8
    assert row.unlocked == 32 and row.covered == 2 and row.refunded == 2 and row.due == 0
    assert fault.contributions == {"g1": D("0.75"), "g2": D("1.25")}
    assert fault.exposed == 4 and fault.covered == 2
    assert [p.action for p in fault.periods] == ["incident", "repair", "restart"]
    assert fault.periods[0].shortage == {"A": 4} and fault.periods[1].stock == {"A": 8}
    assert fault.repair_spent == 9 and fault.restarted == 3 and fault.sales == 44
    assert fault.stopped_sales == 4 and fault.lost_sales == 76
    assert sum(fault.closing.values()) + fault.external + fault.wear == sum(CASH.values())
    assert search.best.closing["g1"] == 3


def test_recovery_does_not_assume_free_material_or_infinite_time() -> None:

    search = solve()
    assert search.best

    choice = search.best

    def test_policy(percentage: int, days: int, cost: int) -> Any:
        return respond(
            search,
            choice,
            Shock(period=1),
            Recovery(accepted_bps=percentage, resume=True, repair_days=days, repair_cost=cost),
        )

    poor = test_policy(1000, 1, 15)
    assert (
        not poor.restarted and poor.repair_spent == 0 and poor.periods[-1].reason == "repair_cash"
    )
    assert poor.periods[-1].repair_gap == 8
    slow = test_policy(1000, 80, 0)
    assert not slow.restarted and slow.periods[-1].reason == "downtime"
    partial = test_policy(7500, 1, 0)
    assert partial.restarted == 2 and partial.sales == 110 and not partial.periods[0].shortage
    assert partial.orders[0].unlocked == 10 and partial.orders[0].earned == 30
    final = respond(
        search,
        search.best,
        Shock(period=3),
        Recovery(accepted_bps=0, resume=True, repair_days=0, repair_cost=0),
    )
    assert final.restarted is None and len(final.periods) == 1 and final.sales == 80


def test_material_holdback_is_limited_to_the_unspent_supplier_margin() -> None:

    search = solve()
    assert search.best
    terms = Recovery(
        accepted_bps=2500, resume=True, repair_days=1, repair_cost=0, immediate_cover=True
    )
    fault = respond(search, search.best, Shock(period=1, material="A"), terms)
    order = fault.orders[0]
    assert order.accepted == 1 and order.earned == 2 and order.held == 4 and order.unlocked == 4
    assert order.prepaid == 4 and fault.exposed == 2 and fault.covered == 1 and order.due == 1
    assert (
        fault.periods[-1].reason == "claims"
        and fault.sales == 40
        and fault.periods[-1].stock == {"A": 5}
    )
    liquid = solve(cash={**CASH, "farm": D(2)})
    assert liquid.best
    recovered = respond(liquid, liquid.best, Shock(period=1, material="A"), terms)
    assert recovered.restarted == 3 and recovered.sales == 80 and recovered.repair_spent == 6
    assert recovered.periods[-1].stock == {"A": 8} and recovered.orders[0].refunded == 1
    assert sum(recovered.closing.values()) + recovered.external == sum(CASH.values()) + 2


def test_protected_money_cannot_be_spent_before_acceptance_or_substitute_a_loan() -> None:

    cash = {"buyer": D(126), "mill": D(0), "bank": D(16)}
    search = solve(
        cash=cash,
        own_limit=0,
        line_limit=16,
        fee_bps=500,
        stages={"start_bps": 0, "work_bps": 0, "cover_bps": 0, "pledges": {}},
    )
    assert search.best
    policy = Recovery(accepted_bps=0, resume=True, repair_days=0, repair_cost=0)
    fault = respond(search, search.best, Shock(period=1), policy)
    assert fault.orders[0].unlocked == 42 and fault.exposed == 0
    assert fault.loan_due == D("16.80") and fault.closing["bank"] == 0
    assert fault.periods[-1].reason == "claims" and fault.closing["buyer"] == 126
    with pytest.raises(DomainError):
        respond(search, search.best, Shock(period=1, material="X"), policy)


def test_no_restart_at_cost_of_late_claim_or_unfunded_machine_wear() -> None:

    old = Payment("old", "mill", "creditor", START + timedelta(days=60), D(4), False)
    rules = Recovery(
        accepted_bps=1000, resume=True, repair_days=2, repair_cost=1, immediate_cover=True
    )
    s = solve(book=[old])
    assert s.best
    fault = respond(s, s.best, Shock(period=1), rules)
    assert fault.periods[-1].reason == "delay" and not fault.restarted
    assert fault.closing["creditor"] == 4 and not fault.delayed
    s = solve(wear_per_minute=1)
    assert s.best
    fault = respond(s, s.best, Shock(period=1), rules)
    assert not fault.restarted and fault.wear_gap == 0 and fault.wear == 4
    assert fault.periods[-1].reason == "finance" and fault.closing["mill"] == 4


def test_rounding_shared_caps_and_physical_quantities() -> None:
    from dataclasses import replace

    group = [Bid(k, D(2), D(20), D(1), D(63)) for k in ("b", "a")]
    s = solve(
        bids=group,
        cash={**CASH, "a": D(63), "b": D(63)},
        market=replace(MARKET, product_scale=0),
        stages={**STAGES, "pledges": {"g1": "0.01", "g2": "0.02"}, "cover_bps": 10000},
    )
    assert s.best and len(s.best.buyers) == 2
    policy = Recovery(
        accepted_bps=4999, resume=False, repair_days=0, repair_cost=0, immediate_cover=True
    )
    fault = respond(s, s.best, Shock(period=1), policy)
    assert [o.accepted for o in fault.orders] == [0, 0]
    assert [(o.recipient, o.covered) for o in fault.orders] == [("a", D("0.02")), ("b", D("0.01"))]
    assert all(
        o.unlocked == 17 and o.covered + o.refunded + o.due == o.exposed for o in fault.orders
    )
    assert fault.closing["carrier"] == 0 and not fault.restarted
    strict = solve(market=replace(MARKET, divisible=False))
    assert strict.best
    with pytest.raises(DomainError):
        respond(strict, strict.best, Shock(period=1), policy)


def test_paired_restart_scenarios_reconcile_exposures_sales_and_money() -> None:
    from cooperative_clearing.modules.clearing.stress.market import generate
    from cooperative_clearing.modules.clearing.stress.restart import compare_restarts

    report = compare_restarts(generate(42, 50, 32)[1])
    assert report["model"] == "restart-v1" and report["cases"] >= 16
    assert report["paired"] > 0
    assert 0 <= report["liquid_pairs"] <= report["paired"]
    for row in report["details"]:
        if row["liquid"]:
            assert row["results"] and row["liquid_cash"] >= row["maker_cash"]
            for k, metric in row["liquid"].items():
                assert k in row["results"]
                assert metric["funds"] + metric["wear"] + metric["external"] == row["opening"]
                assert metric["sales"] + metric["lost_sales"] == row["planned"]
    for row in report["details"]:
        results = row["results"]
        if not results:
            continue
        assert results["goods_0"]["exposed"] <= results["upfront_0"]["exposed"]
        assert results["goods_75"]["sales"] >= results["goods_75"]["stopped_sales"]
        for r in results.values():
            assert r["sales"] + r["lost_sales"] == row["planned"]
            assert r["exposed"] == r["covered"] + r["refunded"] + r["refund_due"]
            assert r["funds"] + r["wear"] + r["external"] == row["opening"]
            assert r["old_arrears"] <= r["stopped_arrears"]


def test_supplier_refunds_before_contributors_cover_the_outstanding_balance() -> None:

    terms = Recovery(accepted_bps=1000, resume=False, repair_days=0, repair_cost=0)
    full = solve()
    assert full.best
    paid = respond(full, full.best, Shock(period=1), terms)
    assert paid.exposed == paid.refunded == 4 and not paid.covered and not paid.refund_due
    assert paid.closing["g1"] == 3 and paid.closing["g2"] == 5
    # An amount received on day 28 becomes available on day 29. Only the
    # outstanding part on day 28 is shared, and late payments exclude that share.
    late = Payment("old", "other", "mill", START + timedelta(days=27), D(5), False)
    partial = solve(cash={**CASH, "mill": D(9), "other": D(5)}, book=[late])
    assert partial.best
    report = respond(partial, partial.best, Shock(period=1), terms)
    assert report.exposed == 4 and report.covered == D("1.50") and report.refunded == D("2.50")
    assert not report.refund_due and report.periods[0].refund_due == D("1.50")
    assert report.closing["buyer"] == 120 and sum(report.contributions.values()) == report.covered


def test_restarted_final_batch_keeps_the_requested_next_order_buffer() -> None:

    # The producer normally ends with 33. Losing 10 on acceptance and skipping
    # one batch removes another 16, leaving 7 when the next run needs 8.
    old = Payment("old", "mill", "other", START + timedelta(days=78), D(42), False)
    rules = Recovery(accepted_bps=7500, resume=True, repair_days=35, repair_cost=0)
    for mandatory in (False, True):
        s = solve(book=[old], cash={**CASH, "buyer": D(168)}, require_buffer=mandatory)
        assert s.best and s.best.closing["mill"] == 33
        fault = respond(s, s.best, Shock(period=1), rules)
        last = fault.periods[-1]
        if mandatory:
            assert last.reason == "start_buffer" and fault.restarted is None
            assert fault.sales == fault.stopped_sales and last.old_arrears == fault.stopped_arrears
        else:
            assert fault.restarted == 3 and fault.closing["mill"] == 7 and last.start_gap == 1


def route(who: str = "backup", price: int = 2, capacity: int = 4, lead: int = 4) -> dict[str, Any]:
    return {
        "material": "A",
        "price": price,
        "lead_days": lead,
        "stages": [{"member_id": who, "days": 2, "external": 1, "capacity": capacity}],
    }


def simulate(
    *,
    prior: list[Payment] | None = None,
    balances: dict[str, D] | None = None,
    goods: bool = False,
    limit: int = 10,
    cost: int = 0,
    **options: Any,
) -> RestartReport:
    cash = {**CASH, "farm": D(8), "backup": D(2), "mill": D(8), "aid": D(12), **(balances or {})}
    search = solve(cash=cash, book=prior)
    assert search.best
    original = search.best.closing.copy()
    policy = Recovery.model_validate(
        {
            "accepted_bps": 0,
            "resume": True,
            "repair_days": 0,
            "repair_cost": cost,
            "continuity": {
                "outage_days": 84,
                "fund": {"aid": "12"},
                "limit": limit,
                "alternatives": [route()],
                **options,
            },
        }
    )
    result = respond(search, search.best, Shock(period=1, material=None if goods else "A"), policy)
    assert sum(result.closing.values()) + result.external + result.wear == sum(cash.values())
    assert result.covered + result.refunded + result.refund_due == result.exposed
    assert search.best.closing == original
    return result


def test_alternate_chain_is_used_for_repair_and_next_production() -> None:
    r = simulate(
        alternatives=[route("small", 1, 3), route("slow", 1, 4, 1), route("costly", 4), route()]
    )
    c = r.continuity
    assert c and r.restarted == 3 and r.sales == 80
    assert [w.paths["A"] for w in c.windows] == [["backup"], ["backup"]]
    assert c.windows[0].rejected["supply"] >= 2
    assert r.closing["backup"] == 10 and r.closing["farm"] == 4
    assert r.periods[1].stock == {"A": 8} and r.periods[-1].stock == {"A": 8}
    assert not c.spent and r.closing["aid"] == 12
    blocked = simulate(alternatives=[])
    assert blocked.restarted is None and blocked.periods[-1].reason == "outage"


def test_grant_is_limited_by_real_surplus_and_cannot_displace_old_payments() -> None:
    # A lost final batch consumes own funds and requires a refund. Leave the
    # mill exactly enough cash to fund production once inventory is restored.
    old = Payment("old", "aid", "other", START + timedelta(days=68), D(4), False)
    result = simulate(goods=True, prior=[old], balances={"mill": D(24)}, alternatives=[])
    c = result.continuity
    assert c and c.locked == {"aid": 8} and c.spent == 8 and c.remaining == 0
    assert result.closing["aid"] == 0 and result.closing["other"] == 4
    assert result.restarted == 3 and not result.delayed
    limited = simulate(goods=True, prior=[old], balances={"mill": D(24)}, limit=3, alternatives=[])
    assert limited.continuity and limited.continuity.spent <= 3
    assert not limited.restarted and limited.closing["other"] == 4


def test_failed_replacement_loses_only_unaccepted_units_and_reroutes_again() -> None:
    first = route("backup", 2)
    second = route("alternate", 3)
    repeat = {"period": 2, "material": "A", "accepted_bps": 2500}
    r = simulate(alternatives=[second, first], repeats=[repeat])
    c = r.continuity
    assert c and not r.restarted and r.sales == 40
    assert [w.paths["A"] for w in c.windows] == [["backup"], ["alternate"]]
    assert r.periods[1].stock["A"] == 5 and r.periods[1].shortage["A"] == 3
    assert r.periods[-1].stock["A"] == 8 and r.repair_spent == 17
    assert len(c.failures) == 1 and c.failures[0].supplier == "backup"
    assert c.failures[0].order.accepted == 1 and c.failures[0].order.refunded == 2
    assert r.closing["alternate"] == 6
    assert simulate(alternatives=[first, second], repeats=[repeat]) == r


def test_repeated_shock_on_operating_route_and_missing_orders() -> None:
    r = simulate(repeats=[{"period": 3, "material": "A", "accepted_bps": 5000}])
    assert r.restarted == 3 and r.sales == 80 and r.periods[-1].shortage == {"A": 2}
    assert r.continuity and r.continuity.failures[0].period == 3
    idle = simulate(alternatives=[], repeats=[{"period": 2, "material": "A", "accepted_bps": 0}])
    assert idle.continuity and not idle.continuity.failures and idle.continuity.skipped == [2]


def test_refuse_conflicts_and_malformed_continuations() -> None:
    failure = {"period": 2, "material": "A", "accepted_bps": 0}
    invalid: list[dict[str, Any]] = [
        {"fund": {"g1": 1}},
        {"fund": {"buyer": 3}},
        {"fund": {"farm": 1}},
        {"fund": {"backup": 1}},
        {"fund": {"aid": "0.001"}},
        {"alternatives": [route("mill")]},
        {"alternatives": [route("farm")]},
        {"alternatives": [{**route(), "material": "X"}]},
        {"repeats": [failure, failure]},
        {"repeats": [{**failure, "period": 1}]},
    ]
    for change in invalid:
        with pytest.raises((DomainError, ValueError)):
            simulate(**change)


def test_matched_continuity_never_invents_a_repeat_or_a_grant() -> None:
    from cooperative_clearing.modules.clearing.stress.continuity import compare_continuity
    from cooperative_clearing.modules.clearing.stress.market import generate

    result = compare_continuity(generate(42, 50, 32)[1])
    assert result["paired"] > 0 and result["cases"] >= 16
    for row in result["details"]:
        for name, case in row["results"].items():
            assert case["funds"] + case["wear"] + case["external"] == row["opening"]
            assert case["spent"] + case["returned"] == case["locked"]
            assert case["covered"] + case["refunded"] + case["refund_due"] == case["exposed"]
            assert case["sales"] + case["lost_sales"] == row["planned"]
            assert case["restarted_ready"] <= case["ready"] <= case["stock_restored"]
            if name in {"outage", "fund_only"}:
                assert not case["restarted"] and not case["spent"]
            if name == "double":
                assert case["failed"] + case["skipped"] == 2


def test_a_restart_does_not_hide_another_loss_or_fabricate_the_next_order() -> None:
    clean = simulate()
    assert clean.continuity and clean.continuity.readiness == "ready"
    loss = simulate(repeats=[{"period": 3, "material": "A", "accepted_bps": 0}])
    assert loss.restarted and loss.continuity and loss.continuity.readiness == "stock"
    missed = simulate(
        repeats=[{"period": 2, "material": "A", "supplier": "farm", "accepted_bps": 0}]
    )
    assert missed.continuity and missed.continuity.skipped == [2] and missed.sales == clean.sales
    assert missed.closing == clean.closing


def test_two_failures_leave_separate_claims_and_capped_funds() -> None:
    s = simulate(
        alternatives=[route(), route("second", 3)],
        balances={"second": D(0)},
        repeats=[{"period": n, "material": "A", "accepted_bps": 2500} for n in (2, 3)],
    )
    c = s.continuity
    assert c and len(c.failures) == 2
    assert c.failures[0].order.refunded == 2
    assert c.failures[1].order.due == 3 and s.refund_due == 3
    assert s.periods[-1].shortage == {"A": 3} and c.readiness == "claims"
    assert sum(c.contributions.values()) == c.spent
    for p in s.periods:
        assert (
            p.funds + p.external + p.wear + p.reserved
            == sum(s.closing.values()) + s.external + s.wear
        )


def test_new_funds_are_consumed_once_and_unused_shares_return_proportionally() -> None:
    # Three contributors, only two have cash. A shock on the recovery order
    # must not let the mill reuse the grant even after the supplier's refund.
    r = simulate(
        goods=True,
        balances={"mill": D(24), "aid": D(3), "helper": D(9)},
        fund={"aid": 3, "helper": 9, "empty": 5},
        alternatives=[],
    )
    c = r.continuity
    assert c and c.locked["empty"] == 0 and c.remaining == 4
    assert c.contributions == {"aid": 2, "helper": 6, "empty": 0}
    assert r.closing["aid"] == 1 and r.closing["helper"] == 3
    again = simulate(
        goods=True,
        balances={"mill": D(24)},
        alternatives=[route("backup", 3)],
        repeats=[{"period": 2, "material": "A", "accepted_bps": 0}],
    )
    assert again.continuity and again.continuity.spent <= 12
    assert sum(w.grant for w in again.continuity.windows) == again.continuity.spent
    assert again.continuity.windows[0].grant == 8
    assert again.continuity.windows[1].grant <= 4 and not again.restarted


def test_alternate_quote_cannot_reuse_the_failed_party_upstream() -> None:
    path = route("grinder", 2)
    path["stages"][0].update({"external": 0, "upstream_price": 1})
    path["stages"].append({"member_id": "farm", "capacity": 4, "days": 2, "external": 1})
    shortage = simulate(alternatives=[path])
    assert shortage.continuity and not shortage.restarted
    assert shortage.periods[1].reason == "outage"
    path["stages"][1]["member_id"] = "new_farm"
    ok = simulate(alternatives=[path])
    assert ok.restarted == 3 and ok.continuity
    assert ok.continuity.windows[0].paths == {"A": ["grinder", "new_farm"]}
    assert ok.closing["grinder"] == 8 and ok.closing["new_farm"] == 0
