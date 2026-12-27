"""Resource renewal and voluntary additional orders on real, finite cash."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.cycle import (
    Bid,
    CycleTerms,
    Market,
    Search,
    evaluate,
)
from cooperative_clearing.shared.domain.errors import DomainError

DAY = date(2031, 1, 1)
MARKET = Market("mill", "truck", D(10), 2, 3, 4, 2)
FIRST = Bid("a", D(2), D(20), D(2), D(66))
CASH = {"a": D(66), "mill": D(0), "bank": D(12)}
TERMS = CycleTerms.model_validate(
    {
        "materials": [{"code": "A", "unit": "KG", "price": "3", "stock": "7", "booked": "1"}],
        "shift": {"code": "M", "day": 2, "minutes": 10, "rate": "1"},
        "job": {"machine": "M", "day": 2, "parts": {"A": "2"}, "minutes": "1", "setup": 2},
        "restock": {"A": {"return_bps": 2500, "price": "3", "limit": "3", "lead_days": 5}},
        "wear_per_minute": "0.25",
        "repeat_capacity": "6",
        "advance_bps": 1000,
        "own_limit": "0",
        "line_limit": "10",
        "fee_bps": 500,
    }
)


def solve(
    terms: CycleTerms = TERMS,
    *,
    bids: list[Bid] | None = None,
    cash: dict[str, D] | None = None,
    contracts: list[Payment] | None = None,
    market: Market = MARKET,
) -> Search:
    return evaluate(
        contracts or [],
        bids or [FIRST],
        cash or CASH,
        DAY,
        market,
        terms,
        "bank" if terms.line_limit else None,
        {},
    )


def test_three_cycles_restore_inputs_and_principal_without_minting_money() -> None:
    result = solve()
    path = result.best
    assert path and path.buyers == ["a"] and result.checked == 1
    assert len(path.periods) == 3 and path.volume == 6 and path.sales == 60
    assert path.margin == D("17.70")
    assert path.peak_draw == 2 and path.financing_fees == D("0.30")
    for i, p in enumerate(path.periods, 1):
        raw = p.materials[0]
        assert (raw.opening, raw.used, raw.returned, raw.purchased, raw.closing) == tuple(
            map(D, (6, 4, 1, 3, 6))
        )
        assert raw.arrival == DAY + timedelta(days=28 * (i - 1) + 10)
        assert p.advance == 2 and p.draw == p.repaid == 2 and p.fee == D("0.10")
        assert p.outlay == 4 and p.restock_cost == 9 and p.wear == 1 and p.margin == D("5.90")
        assert p.funds + p.cumulative_external + p.cumulative_wear == 78
    assert path.closing == {"a": 0, "bank": D("12.30"), "mill": D("17.70"), "truck": D(6)}
    assert CASH["a"] == 66


def test_long_lead_requires_prefunding_and_late_supply_is_not_counted() -> None:
    raw = TERMS.restock["A"]

    def lead(days: int) -> CycleTerms:
        return TERMS.model_copy(
            update={"restock": {"A": raw.model_copy(update={"lead_days": days})}}
        )

    assert solve(lead(30)).blocked == {"lead_time": 1}
    assert solve(lead(24)).blocked == {"finance": 1}
    plan = solve(lead(24).model_copy(update={"line_limit": D(12)})).best
    assert (
        plan
        and plan.peak_draw == 11
        and plan.periods[0].materials[0].arrival == DAY + timedelta(days=24)
    )
    assert solve(
        TERMS.model_copy(update={"restock": {"A": raw.model_copy(update={"limit": D(2)})}})
    ).blocked == {"supply": 1}
    assert solve(TERMS.model_copy(update={"wear_per_minute": D(2)})).blocked == {"margin": 1}


def test_no_spending_the_same_cash_twice_and_no_displaced_payments() -> None:
    assert solve(bids=[replace(FIRST, budget=D(65))]).blocked == {"budget": 1}
    short = solve(cash={**CASH, "a": D(65)})
    assert short.best is None and short.example and short.example.period == 3
    assert short.example.shortage == 1 and short.example.reason == "buyer_cash"
    for party, amount in [("bank", 12), ("a", 60)]:
        loss = solve(contracts=[Payment("p", party, "next", DAY, D(amount), False)])
        assert loss.best is None and loss.blocked == {"delay": 1}
    with pytest.raises(DomainError):
        solve(bids=[FIRST, FIRST])
    with pytest.raises(DomainError):
        solve(bids=[replace(FIRST, buyer="bank")])


def test_additional_orders_can_service_debt_with_next_day_receipts() -> None:
    debt = Payment("due", "mill", "warehouse", DAY - timedelta(days=1), D(15), True)
    result = solve(contracts=[debt])
    assert result.baseline == [D(15)] * 3
    assert result.best and result.best.avoided == 15
    assert [p.arrears for p in result.best.periods] == [D("9.10"), D("3.20"), D(0)]
    assert result.best.closing["warehouse"] == 15


def test_orders_pool_fixed_setup_and_selection_is_independent_of_submission_order() -> None:
    second = Bid("b", D(1), D(10), D(0), D(30))
    third = replace(second, buyer="c")
    options = [second, third, replace(FIRST, quantity=D(5))]
    cash = {**CASH, "b": D(30), "c": D(30)}
    result = solve(bids=options, cash=cash)
    assert result.checked == 7 and result.best and result.best.buyers == ["b", "c"]
    assert result.best.periods[0].outlay == 4
    assert result.best == solve(bids=options[::-1], cash=cash).best


def test_internal_financing_cannot_exceed_actual_lender_cash() -> None:
    assert solve(cash={**CASH, "bank": D("1.99")}).blocked == {"finance": 1}
    self_funded = TERMS.model_copy(
        update={"line_limit": D(0), "fee_bps": 0, "own_limit": D(4), "advance_bps": 0}
    )
    plan = solve(self_funded, cash={**CASH, "mill": D(4)}).best
    assert plan and plan.peak_draw == 0 and plan.margin == 18
    paid = solve(self_funded.model_copy(update={"advance_bps": 10000})).best
    assert paid and paid.periods[0].advance == 4 and paid.sales == 60


def test_initial_top_up_is_paid_once_and_must_arrive_before_the_run() -> None:
    low = TERMS.materials[0].model_copy(update={"stock": D(4)})
    terms = TERMS.model_copy(
        update={
            "materials": [low],
            "restock": {"A": TERMS.restock["A"].model_copy(update={"limit": D(4), "lead_days": 1})},
        }
    )
    funded = solve(terms).best
    assert funded and [p.initial_cost for p in funded.periods] == [3, 0, 0]
    assert funded.periods[0].materials[0].closing == funded.periods[1].materials[0].opening == 4
    late = terms.model_copy(
        update={"restock": {"A": terms.restock["A"].model_copy(update={"lead_days": 2})}}
    )
    assert solve(late).blocked == {"initial_stock": 1}


def test_unfunded_sales_or_storage_cannot_hide_a_loss() -> None:
    assert solve(market=replace(MARKET, dispatch=0)).blocked == {"dispatch": 1}
    tight = TERMS.shift.model_copy(update={"booked": 8})
    assert solve(TERMS.model_copy(update={"shift": tight})).blocked == {"equipment": 1}
    assert solve(TERMS.model_copy(update={"repeat_capacity": D(1)})).blocked == {"capacity": 1}
    early = TERMS.model_copy(
        update={
            "materials": [TERMS.materials[0].model_copy(update={"stock": D(1)})],
            "restock": {
                "A": TERMS.restock["A"].model_copy(update={"limit": D(10), "lead_days": 1})
            },
            "line_limit": D(16),
        }
    )
    assert solve(early, cash={**CASH, "bank": D(16)}).blocked == {"repayment": 1}


def test_cycle_experiment_has_matching_ledger_and_no_credit_created_by_a_limit() -> None:
    from cooperative_clearing.modules.clearing.stress.cycle import compare_cycles
    from cooperative_clearing.modules.clearing.stress.market import generate

    report = compare_cycles(generate(42, 50, 32)[1])
    assert report["cases"] >= 16
    assert report["model"] == "cycle-v1"
    assert report["summary"]["expensive"]["completed"] == 0
    assert report["blocked"]["reduced"]["budget"] == 6 * report["cases"]
    assert report["summary"]["reduced"]["volume"] <= 3 * report["cases"]
    for key in ("advance", "broad"):
        buffered = report["summary"][key + "_buffered"]
        assert buffered["completed"] == buffered["next_ready"]
        assert (
            report["summary"][key]["next_ready"]
            <= buffered["completed"]
            <= report["summary"][key]["completed"]
        )
    for c in report["details"]:
        for name, p in c["paths"].items():
            assert p["funds"] + p["wear"] + p["spent"] == c["funds"]
            if not p["completed"]:
                assert p["end_arrears"] == c["baseline"][-1] and p["sales"] == 0
                continue
            assert p["drawn"] == p["repaid"]
            assert p["margin"] > 0 and p["end_arrears"] <= c["baseline"][-1]
            assert p["bought"] + p["returned"] == p["used"]
            assert p["volume"] <= 3 if name == "shortage" else p["volume"] <= 9


def test_check_cash_after_the_last_sale_without_assuming_a_fourth_order() -> None:
    path = solve().best
    assert path and path.next_buyer_gap == 22 and path.next_start_gap == 0
    strict = TERMS.model_copy(update={"require_buffer": True})
    constrained = solve(strict)
    assert constrained.blocked == {"buyer_buffer": 1}
    assert constrained.example and constrained.example.shortage == 22
    covered = solve(strict, cash={**CASH, "a": D(88)}).best
    assert covered and covered.next_buyer_gap == covered.next_start_gap == 0
    assert covered.sales == path.sales and covered.closing["a"] == 22
    # The loan is recovered each month but its owner pays another debt on day 84.
    debt = Payment("debt", "bank", "next", DAY + timedelta(days=83), D(12), False)
    available = {**CASH, "a": D(88)}
    last = solve(cash=available, contracts=[debt]).best
    assert last and last.next_buyer_gap == 0 and last.next_start_gap == D("1.70")
    assert solve(strict, cash=available, contracts=[debt]).blocked == {"start_buffer": 1}


def test_rounding_for_a_small_order_does_not_disqualify_a_measurable_batch() -> None:
    job = TERMS.job.model_copy(update={"parts": {"A": D("0.000000000001")}})
    bids = [replace(FIRST, quantity=D("0.5"), buyer=buyer) for buyer in ("a", "b")]
    result = solve(TERMS.model_copy(update={"job": job}), bids=bids, cash={**CASH, "b": D(66)})
    assert result.best and result.best.buyers == ["a", "b"]
    assert result.blocked == {"precision": 2}


def test_each_input_renews_separately_and_recovery_rounds_down_to_lot_scale() -> None:
    second = TERMS.materials[0].model_copy(
        update={"code": "B", "unit": "pcs", "stock": D(3), "booked": D(0), "price": D(1)}
    )
    restock = TERMS.restock["A"].model_copy(update={"return_bps": 5000, "price": D(1)})
    recipe = TERMS.job.model_copy(update={"parts": {"A": D(2), "B": D("1.5")}})
    terms = TERMS.model_copy(
        update={
            "materials": [*TERMS.materials, second],
            "restock": {**TERMS.restock, "B": restock},
            "job": recipe,
        }
    )
    chosen = evaluate([], [FIRST], CASH, DAY, MARKET, terms, "bank", {"B": 0}).best
    assert chosen
    for p in chosen.periods:
        a, b = p.materials
        assert a.closing == 6 and b.closing == 3
        assert b.used == 3 and b.returned == 1 and b.purchased == 2
        assert p.restock_cost == 11 and p.margin == D("3.90")
    assert chosen.financing_fees == D("0.30")
