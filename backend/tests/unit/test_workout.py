"""Scheduled principal, conditional credit and funded reciprocal demand."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from cooperative_clearing.modules.clearing.domain.arrears import settle_period
from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.clearing.stress.distress import compare_distress
from cooperative_clearing.modules.clearing.stress.market import generate
from cooperative_clearing.modules.exchange.domain.workout import Progress, schedule
from cooperative_clearing.modules.risk.domain.distress import (
    DistressReport,
    Window,
    project,
    recurring_distress,
)
from cooperative_clearing.modules.risk.domain.liquidity import LiquidityLine, liquidity_lines
from cooperative_clearing.modules.risk.domain.reserve import ReserveRules
from cooperative_clearing.shared.domain.errors import DomainError

DAY = date(2030, 1, 1)


def test_schedule_rebalances_only_future_slots_without_extending_maturity() -> None:
    def view(left: str, day: int) -> Progress:
        return schedule(D("10.01"), D(left), 2, DAY, 3, 7, DAY + timedelta(days=day))

    start = view("10.01", 0)
    assert [i.amount for i in start.future] == [D("3.34"), D("3.34"), D("3.33")]
    assert view("10.00", 7).status == "WAITING"
    assert view("6.67", 1).future[0].due == DAY + timedelta(days=14)
    early = view("4.99", 8)
    assert early.status == "ON_TRACK" and early.paid == D("5.02")
    assert [i.amount for i in early.future] == [D("2.50"), D("2.49")]
    late = view("8.00", 15)
    assert late.status == "MISSED" and late.due_now == D("4.67")
    assert late.future[0].due == DAY + timedelta(days=21)
    assert late.future[0].amount == D("3.33")
    assert view("1.02", 22).due_now == D("1.02")
    assert view("0", 1).status == "COMPLETED"
    for cents in range(0, 1002, 13):
        for day in (0, 7, 8, 14, 15, 21, 22):
            left = D(cents).scaleb(-2)
            plan = view(str(left), day)
            assert plan.due_now + sum(i.amount for i in plan.future) == left
            assert all(i.amount > 0 for i in plan.future)
    for amount, residual in [("0.02", "0.02"), ("10.011", "2"), ("10.01", "11")]:
        with pytest.raises(DomainError):
            schedule(D(amount), D(residual), 2, DAY, 3, 7, DAY)


def test_only_conditional_stock_limit_can_reopen_headroom() -> None:
    old = Payment("old", "x", "z", DAY, D(7), True)

    def line(bps: int, used: int = 15) -> LiquidityLine:
        return liquidity_lines(
            [old],
            {"x": D(used)},
            {"x": D("99.99")},
            debt_limit=D(100),
            weight_bps=100,
            scale=2,
            workout_limits={"x": bps},
        )[0]

    assert line(0).reason == "OVERDUE"
    assert (line(2500).ceiling, line(2500).available) == (D("24.99"), D("9.99"))
    assert line(2500, 25).excess == D("0.01")
    with pytest.raises(DomainError):
        line(10000)


def test_installments_preserve_priority_age_and_indivisibility() -> None:
    old = Payment("a", "x", "y", DAY - timedelta(days=8), D(10), True)
    new = Payment("b", "x", "z", DAY, D(4), False)
    for amount in (2, 7):
        result = settle_period(
            [new, old],
            {"x": D(amount), "y": D(0), "z": D(0)},
            DAY,
            DAY,
            set(),
            installments={"a": D(3)},
        )
        assert result.cash == {"x": D(0), "y": min(D(amount), D(3)), "z": max(D(amount) - 3, D(0))}
        assert result.unpaid[0].deadline == old.deadline
        assert result.unpaid[0].amount == 10 - min(amount, 3)
    with pytest.raises(DomainError):
        settle_period([new], {"x": D(1), "z": D(0)}, DAY, DAY, set(), installments={"b": D(2)})


def path(
    *, periods: int = 0, bps: int | None = None, demand: bool = False, freeze: bool = False
) -> DistressReport:
    old = Payment("debt", "x", "y", DAY, D(10), False)
    # y receives 10 during the first halt. Two future orders from x and
    # its affiliate share a single credit allowance.
    cash = Payment("funds", "z", "y", DAY, D(10), False)
    end = DAY + timedelta(days=3)
    orders = [
        Payment("income", "y", "x", end, D(10), False),
        Payment("small", "x", "z", end, D(4), False),
        Payment("large", "w", "z", end, D(6), False),
    ]
    windows = [
        Window(DAY, DAY + timedelta(days=1), [old, cash], {"x"}),
        Window(end - timedelta(days=1), end, orders, {"x"} if freeze else set()),
        Window(end + timedelta(days=1), end + timedelta(days=2), [], set()),
    ]
    return project(
        windows,
        active=set("xyzw"),
        groups={"w": "x"},
        rules=ReserveRules(D(100), D(10), D(50), D(50), 1),
        target=D(100),
        balance=D(0),
        holds={},
        spent={},
        covered={},
        paid_sources={},
        scale=0,
        refill=D(0),
        cashless=True,
        workout_periods=periods,
        credit_bps=bps,
        counter_demand=demand,
    )


def test_partial_group_budget_schedule_and_repeated_stop() -> None:
    ordinary = path()
    result = path(periods=2, bps=5000, freeze=True)
    first, second, last = result.periods
    assert first == ordinary.periods[0]
    assert second.deferred == 6 and second.new_due == 14
    assert second.workout and second.workout.scheduled == 5
    assert second.workout.postponed == 5 and second.workout.shortfall == 5
    assert last.workout and last.workout.scheduled == 12
    assert last.old_paid == 10 and last.old_unpaid == 4
    assert last.oldest_days == 3
    with pytest.raises(DomainError):
        path(periods=1)
    with pytest.raises(DomainError):
        path(bps=10001)


def test_counter_demand_only_moves_funded_reciprocal_orders_and_closes_old_balance() -> None:
    ordinary = path(bps=0)
    result = path(bps=0, demand=True)
    assert result.periods[0] == ordinary.periods[0]
    assert ordinary.periods[1].old_paid == 0
    second = result.periods[1]
    assert second.workout and second.workout.received == 10
    assert second.old_paid == 10 and second.arrears == 0 and second.deferred == 10
    assert second.workout.recovered == 1 and second.workout.initial_remaining == 0
    assert all(w.closing_cash == 10 and not w.paid for w in result.periods)


def test_spare_cash_can_prepay_after_the_periods_mandatory_orders() -> None:
    old = Payment("a", "x", "y", DAY - timedelta(days=8), D(10), True)
    new = Payment("b", "x", "z", DAY, D(4), False)
    result = settle_period(
        [new, old], {"x": D(9), "y": D(0), "z": D(0)}, DAY, DAY, set(), installments={"a": D(3)}
    )
    assert result.cash == {"x": D(0), "y": D(5), "z": D(4)}
    assert result.unpaid[0].amount == 5


def test_paired_counter_demand_reports_control_on_same_calendar() -> None:
    result = recurring_distress(
        [
            Payment("xy", "x", "y", DAY, D(10), False),
            Payment("yx", "y", "x", DAY + timedelta(days=1), D(10), False),
        ],
        start=DAY,
        waves=3,
        freeze=1,
        relapse=0,
        stops={"x"},
        active=set("xy"),
        groups={},
        rules=ReserveRules(D(100), D(10), D(50), D(50), 1),
        target=D(100),
        balance=D(0),
        holds={},
        spent={},
        covered={},
        paid_sources={},
        scale=0,
        refill=D(0),
        cashless=True,
        counter_demand=True,
    )
    assert result.control and result.control.arrears == result.final_arrears.total == 60
    assert result.control.over_horizon == result.final_arrears.over_horizon
    assert result.periods[-1].workout and result.periods[-1].workout.initial_debtors == 2
    # There is a reciprocal order, but the buyer has no money to pay for it.
    assert result.periods[1].workout and result.periods[1].workout.matched == 20
    assert result.periods[1].workout.received == 0


def test_paired_synthetic_recovery_separates_timing_from_routing_and_cash_loss() -> None:
    result = compare_distress(generate(42, 50, 27)[1], workout=True)
    summaries = result["summary"]
    initial = summaries["relapse"]["admitted"]
    for name, summary in summaries.items():
        assert summary["admitted"] + summary["deferred"] == initial
        assert summary["received"] <= summary["matched"]
        assert summary["recovered"] <= summary["initial_debtors"]
        assert summary["min_balance"] >= result["floor"]
        for row in result["worst"][name]["periods"][1:]:
            plan = row["workout"]
            assert plan["scheduled"] + plan["postponed"] == row["opening_arrears"]
            assert plan["scheduled"] - plan["shortfall"] + plan["prepaid"] == row["old_paid"]
            assert row["old_unpaid"] + row["new_unpaid"] == row["arrears"]
    assert summaries["timing"]["redirected"] == 0 < summaries["demand"]["redirected"]
    for before, after in [
        ("relapse", "demand"),
        ("combined", "combined_demand"),
        ("cashless", "cashless_demand"),
    ]:
        differences = result["demand_comparison"][before]
        assert len(differences) == result["cases"]
        assert (
            sum(differences) == summaries[after]["end_arrears"] - summaries[before]["end_arrears"]
        )
