"""Calendar boundaries, finite reserves and actual diversification of repeat production."""

from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.cycle import Bid, CycleTerms, Market, evaluate
from cooperative_clearing.modules.risk.domain.outlook import (
    Forecast,
    Outlook,
    forecast,
    month_start,
)
from cooperative_clearing.shared.domain.errors import DomainError

START = date(2032, 1, 31)
MARKET = Market("mill", "carrier", D(10), 2, 3, 5, 2)


def route(who: str = "backup", price: int = 2) -> dict[str, Any]:
    return {
        "material": "A",
        "price": price,
        "lead_days": 4,
        "stages": [{"member_id": who, "capacity": 4, "days": 2, "external": 1}],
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
    "chain": {"sources": {"A": route("farm")["stages"]}},
}
BASE_PLAN: dict[str, Any] = {
    "months": 12,
    "fund": {"aid": 30},
    "target": 10,
    "monthly": 3,
    "limit": 10,
    "outage_days": 38,
    "alternatives": [route()],
    "diversify": True,
    "premium_bps": 0,
}


def failure(n: int, who: str | None = None, ratio: int = 0) -> dict[str, Any]:
    return {"month": n, "material": "A", "accepted_bps": ratio, "supplier": who}


def simulate(
    *,
    budget: int = 1008,
    prior: list[Payment] | None = None,
    balances: dict[str, int] | None = None,
    income: int = 40,
    base: dict[str, Any] | None = None,
    **changes: Any,
) -> Forecast:
    cash = {
        k: D(v)
        for k, v in {
            "buyer": 1050,
            "mill": 8,
            "farm": 75,
            "aid": 30,
            "backup": 80,
            **(balances or {}),
        }.items()
    }
    terms = CycleTerms.model_validate({**BASE, "stages": None, **(base or {})})
    search = evaluate(
        [],
        [Bid("buyer", D(4), D(income), D(2), D(budget))],
        cash,
        START,
        MARKET,
        terms,
        None,
        {"A": 0},
    )
    assert search.best
    before = search.best.closing.copy()
    config = Outlook.model_validate({**BASE_PLAN, **changes})
    r = forecast(search, search.best, config, prior or [])
    assert search.best.closing == before
    assert len(r.periods) == config.months
    assert r.deposited == r.spent + r.returned == sum(r.deposits.values())
    assert sum(r.contributions.values()) == r.spent
    assert sum(r.closing.values()) + r.external + r.wear == sum(cash.values())
    assert r.sales + r.lost_sales == income * config.months
    assert r.refunded + r.refund_due == r.exposed
    assert len(r.failures) + len(r.skipped) == len(config.crises)
    held = D(0)
    for p in r.periods:
        assert p.funds + p.reserve + p.external + p.wear == sum(cash.values())
        assert p.reserve == held + p.deposit - p.grant
        held = p.reserve
        assert D(0) <= p.deposit <= config.monthly and 0 <= p.grant <= config.limit
        assert 0 <= p.reserve <= config.target
    assert held == r.returned
    return r


def test_months_do_not_drift_or_reset_budgets() -> None:
    assert month_start(START, 1) == date(2032, 2, 29)
    assert month_start(START, 2) == date(2032, 3, 31)
    result = simulate(months=24, budget=126)
    assert result.through == date(2034, 1, 30)
    assert result.running == 3 and result.sales == 120
    assert not result.ready
    assert result.longest_pause == 21 and result.periods[3].reason == "budget"
    assert result.deposited == 10 and result.spent == 0 and result.closing["aid"] == 30
    assert [p.reserve for p in result.periods[:5]] == [3, 6, 9, 10, 10]


def test_rotation_respects_premium_and_common_upstream_concentration() -> None:
    r = simulate(months=24)
    assert r.running == 24 and r.periods[0].start == START
    assert r.sources["A"].ordered == {"farm": 48, "backup": 48}
    assert r.sources["A"].peak_bps == 5000
    expensive = simulate(alternatives=[route(price=3)], premium_bps=4999)
    assert expensive.sources["A"].ordered == {"farm": 48}
    assert simulate(alternatives=[route(price=3)], premium_bps=5000).sources["A"].peak_bps == 5000
    alt = route()
    alt["stages"][0]["upstream_price"] = 1
    alt["stages"].append({"member_id": "farm", "days": 2, "capacity": 4, "external": 1})
    common = simulate(alternatives=[alt])
    assert common.sources["A"].peak_bps == 10000
    assert common.sources["A"].links["farm"] == 48


def test_month_end_and_future_senior_payments_limit_deposits() -> None:
    one = Payment("old", "aid", "saver", date(2032, 3, 30), D(9), False)
    two = Payment("next", "aid", "saver", date(2033, 1, 30), D(17), False)
    r = simulate(prior=[one, two])
    assert r.deposits == {"aid": 4} and r.closing["saver"] == 26
    assert r.closing["aid"] == 4 and not r.delayed
    old = Payment("large", "buyer", "saver", date(2033, 1, 30), D(900), False)
    guarded = simulate(prior=[old])
    assert guarded.running == 3 and guarded.periods[3].reason == "delay"
    assert not guarded.delayed and guarded.closing["saver"] == 900


def test_actual_draw_then_refill_and_repeated_shortage() -> None:
    r = simulate(
        income=25,
        balances={"mill": 6},
        alternatives=[route(price=4), route("second", 5)],
        crises=[failure(1), failure(2, ratio=2500), failure(8)],
        outage_days=66,
        monthly=6,
    )
    assert [p.paths["A"] for p in r.periods[:3]] == [["farm"], ["backup"], ["second"]]
    assert r.periods[1].shortage == {"A": 3}
    assert r.periods[2].purchased == {"A": 3}
    assert r.periods[1].grant > 0 and r.periods[2].deposit > 0
    assert r.refills >= 1 and r.spent > 0 and r.deposited <= 30
    assert r.periods[3].action == "restart"
    assert len(r.failures) == 3
    assert r.failures[1].order.accepted == 1
    assert r.periods[1].stock == {"A": 5}


def test_disruptions_do_not_change_route_choice_or_create_orders() -> None:
    r = simulate(
        crises=[failure(1, "backup"), failure(2), failure(3), failure(12)], outage_days=365
    )
    assert r.skipped == [1, 12]
    assert [x.supplier for x in r.failures] == ["backup", "farm"]
    assert r.periods[3].reason == "outage" and r.periods[-1].shortage == {"A": 4}
    assert r.running == 2 and r.longest_pause == 10 and not r.ready
    assert r == simulate(
        crises=[failure(3), failure(2), failure(1, "backup"), failure(12)], outage_days=365
    )


def test_last_failure_and_seller_debt_must_be_visible() -> None:
    r = simulate(crises=[failure(12)])
    assert r.running == 12 and not r.ready and r.periods[-1].shortage == {"A": 4}
    blocked = simulate(crises=[failure(1)], balances={"farm": 0}, diversify=False)
    assert blocked.refund_due == 4 and blocked.periods[1].reason == "claims"
    assert not blocked.ready and blocked.running == 1


def test_invalid_outlook_never_allows_conflicting_or_unknown_routes() -> None:
    changes: dict[str, Any]
    for changes in (
        {"months": 11},
        {"months": 25},
        {"crises": [failure(13)]},
        {"fund": {"buyer": 5}},
        {"crises": [failure(4), failure(4)]},
        {"crises": [failure(2, "elsewhere")]},
        {"monthly": 0},
        {"target": 0},
        {"fund": {}},
        {"premium_bps": 10001},
        {"alternatives": [route("farm")]},
        {"monthly": "0.001"},
    ):
        with pytest.raises((DomainError, ValidationError)):
            simulate(**changes)


def test_production_series_match_months_money_and_repeated_crises() -> None:
    from cooperative_clearing.modules.clearing.stress.market import generate
    from cooperative_clearing.modules.clearing.stress.resilience import compare_resilience

    report = compare_resilience(generate(42, 50, 32)[1])
    assert report["paired"] > 0
    for row in report["details"]:
        if row["buyers"]:
            assert len(row["results"]) == 16
        for name, item in row["results"].items():
            months = int(name[:2])
            assert item["running"] + item["idle"] + item["repair"] == months
            assert item["sales"] + item["lost_sales"] == row["order"] * months
            assert item["deposited"] == item["spent"] + item["returned"]
            assert item["funds"] + item["external"] + item["wear"] == row["opening"]
            assert item["refunded"] + item["refund_due"] == item["exposed"]
            assert item["failed"] + item["skipped"] == item["events"]
            if name.endswith("_baseline"):
                assert not item["events"] and not item["spent"]


def test_one_time_input_build_and_monthly_payroll_are_not_tripled() -> None:
    base = {
        "materials": [{"code": "A", "unit": "kg", "stock": 3, "price": 2}],
        "chain": {
            "wages": {"buyer": "1"},
            "sources": {"A": [{"member_id": "farm", "capacity": 5, "days": 1, "external": 1}]},
        },
        "restock": {"A": {"price": 2, "limit": 5, "lead_days": 1, "return_bps": 0}},
        "own_limit": 10,
    }
    r = simulate(base=base, balances={"mill": 10}, diversify=False)
    assert r.periods[0].purchased == {"A": 5} and r.periods[1].purchased == {"A": 4}
    assert r.closing["buyer"] == 1050 - 12 * (42 - 4)
    assert r.sources["A"].ordered == {"farm": 49}


def test_long_calendar_uses_actual_receipts_not_promised_income() -> None:
    # End-of-month receipts on days 29 to 31 must be available the next month.
    receipts = [
        Payment(
            f"receipt-{i}",
            "customer",
            "buyer",
            month_start(START, i) - date.resolution,
            D(42),
            False,
        )
        for i in range(3, 24)
    ]
    r = simulate(months=24, balances={"buyer": 126, "customer": 882}, prior=receipts)
    assert r.running == 24 and r.closing["customer"] == r.closing["buyer"] == 0
    empty = simulate(months=24, balances={"buyer": 126, "customer": 0}, prior=receipts)
    assert empty.running == 3 and empty.periods[-1].old_arrears == 882
    assert not empty.ready and empty.readiness == "buyer_cash"


def test_readiness_rechecks_the_next_sale_after_a_costly_emergency_purchase() -> None:
    r = simulate(income=25, alternatives=[route(price=4)], crises=[failure(11)], outage_days=150)
    assert not r.periods[-1].shortage and r.periods[-1].action == "repair"
    assert not r.ready and r.readiness == "finance"
    assert r.running == 11


def test_no_repeat_authorization_from_a_replenished_donor_balance() -> None:
    result = simulate(
        income=25,
        months=24,
        fund={"aid": 4, "other": 6},
        target=8,
        monthly=5,
        limit=8,
        balances={"other": 6, "mill": 6},
        alternatives=[route(price=4)],
        crises=[failure(1), failure(6), failure(11), failure(15), failure(22)],
    )
    assert result.deposits["aid"] <= 4 and result.deposits["other"] <= 6
    assert result.deposited <= 10 and result.spent <= 10
    assert all(0 <= v <= result.deposits[k] for k, v in result.contributions.items())


def test_upstream_outage_disables_all_shared_routes_and_keeps_the_direct_seller_liable() -> None:
    first = route("farm")
    second = route("backup")
    for offer in (first, second):
        offer["stages"][0]["upstream_price"] = 1
        offer["stages"][0]["external"] = 0
        offer["stages"].append({"member_id": "hub", "capacity": 4, "days": 2, "external": 1})
    config: dict[str, Any] = {
        "base": {"chain": {"sources": {"A": first["stages"]}}},
        "crises": [failure(1, "hub"), failure(2, "hub")],
        "outage_days": 365,
    }
    r = simulate(alternatives=[second, route("other", 3)], **config)
    assert r.periods[0].failed_link == "hub" and r.failures[0].supplier == "farm"
    assert r.failures[0].order.refunded == 8
    assert r.periods[1].paths["A"] == ["other"] and r.periods[1].rejected["outage"] == 2
    assert r.skipped == [2] and r.running == 11
    stopped = simulate(alternatives=[second], **config)
    assert stopped.running == 1 and stopped.periods[1].reason == "outage"
