"""Carry personal cash, individual residual claims and fund use through a relapse."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from cooperative_clearing.modules.clearing.domain.arrears import aging, settle_period
from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.clearing.stress.distress import compare_distress
from cooperative_clearing.modules.clearing.stress.market import generate
from cooperative_clearing.modules.risk.domain.distress import DistressReport, recurring_distress
from cooperative_clearing.modules.risk.domain.reserve import AdaptiveRules, ReserveRules
from cooperative_clearing.shared.domain.errors import DomainError

DAY = date(2030, 1, 1)


def payment(
    key: str, sender: str, receiver: str, day: int, amount: str, partial: bool = True
) -> Payment:
    return Payment(key, sender, receiver, DAY + timedelta(days=day), D(amount), day < 0, partial)


def test_age_and_stock_follow_original_due_dates_and_remaining_principal() -> None:
    book = [
        payment("a", "x", "y", -16, "0.01"),
        payment("b", "x", "z", -3, "20"),
        payment("c", "z", "y", -14, "40"),
        payment("d", "y", "z", 1, "10"),
    ]
    view = aging(book, DAY, 14)
    assert (view.total, view.over_horizon, view.count) == (D("60.01"), D("40.01"), 3)
    assert [(m.member_id, m.oldest_days, m.amount) for m in view.members] == [
        ("x", 16, D("20.01")),
        ("z", 14, D(40)),
    ]


def test_cash_is_not_reset_old_debt_is_retried_and_receipts_wait_until_tomorrow() -> None:
    rows = [payment("xy", "x", "y", 0, "10"), payment("yz", "y", "z", 0, "9")]
    start = {"x": D("8.01"), "y": D(0), "z": D(0)}
    first = settle_period(rows, start, DAY, DAY, {"x"})
    assert first.cash == start and first.paid == 0
    second = settle_period(
        first.unpaid, first.cash, DAY + timedelta(days=1), DAY + timedelta(days=1), set()
    )
    assert second.cash == {"x": D(0), "y": D("8.01"), "z": D(0)}
    assert second.paid == D("8.01") and second.unpaid[0].deadline == DAY
    third = settle_period(
        second.unpaid, second.cash, DAY + timedelta(days=2), DAY + timedelta(days=2), set()
    )
    assert third.cash["z"] == D("8.01")
    assert {p.key: p.amount for p in third.unpaid} == {"xy": D("1.99"), "yz": D("0.99")}
    assert first.cash == start and rows[0].amount == D(10)


def test_oldest_indivisible_blocks_younger_debt_until_funded_even_on_quiet_days() -> None:
    old = payment("old", "x", "y", -15, "10", False)
    new = payment("new", "x", "z", 0, "1")
    inflow = payment("cash", "y", "x", 0, "3")
    cash = {"x": D(7), "y": D(3), "z": D(0)}
    result = settle_period([new, old, inflow], cash, DAY, DAY + timedelta(days=3), set())
    assert result.paid == 13 and [p.key for p in result.unpaid] == ["new"]
    assert result.cash["y"] == 10 and result.cash["z"] == 0
    assert result == settle_period([old, inflow, new], cash, DAY, DAY + timedelta(days=3), set())
    with pytest.raises(DomainError):
        settle_period([old, old], cash, DAY, DAY, set())


def test_distress_carries_principal_and_cash_and_detects_a_shock_during_refill() -> None:
    rules = ReserveRules(D(100), D(10), D(50), D(50), 2)
    book = [payment("xy", "x", "y", 0, "30"), payment("yz", "y", "z", 1, "30")]
    result = recurring_distress(
        book,
        start=DAY,
        waves=5,
        freeze=2,
        relapse=4,
        stops={"x"},
        active=set("xyz"),
        groups={},
        rules=rules,
        target=D(100),
        balance=D(100),
        holds={},
        spent={},
        covered={},
        paid_sources={},
        scale=2,
        refill=D("5.01"),
    )
    first, second, third, fourth, last = result.periods
    assert (first.paid, first.arrears, first.debtors) == (D(30), D(30), 1)
    assert (second.opening, second.inflow, second.paid) == (D(70), D("5.01"), D(20))
    assert second.old_unpaid == 30 and second.new_unpaid == 40 and second.persistent_debtors == 1
    # x releases 30. The next day y pays the old 10 and another 20 to z.
    assert third.old_paid == 40 and third.new_paid == 20 and third.arrears == 70
    assert fourth.during_recovery and result.relapse_during_recovery
    assert [row.shock for row in result.periods] == [True, True, False, True, False]
    assert result.final_arrears.total == last.arrears and result.final_arrears.over_horizon > 0
    assert result.longest_streak == 5
    assert sum(p.paid for p in result.periods) == 50
    for previous, current in zip(result.periods[:-1], result.periods[1:], strict=True):
        assert previous.closing_cash == current.opening_cash
        assert previous.arrears == current.opening_arrears
        assert previous.closing == current.opening
    for p in result.periods:
        assert p.arrears == p.opening_arrears + p.new_due - p.old_paid - p.new_paid
        assert p.closing_cash + p.closing == p.opening_cash + p.opening + p.inflow
        assert p.closing >= rules.protected_floor
    assert book[0].amount == 30


def test_initial_overdue_and_holds_enter_once_and_no_dues_are_fabricated() -> None:
    rules = ReserveRules(D(100), D(10), D(50), D(50), 2)
    book = [payment("late", "x", "y", -9, "30")]
    result = recurring_distress(
        book,
        start=DAY,
        waves=4,
        freeze=2,
        relapse=4,
        stops={"x"},
        active=set("xy"),
        groups={},
        rules=rules,
        target=D(100),
        balance=D(100),
        holds={"y": D(10)},
        spent={"y": D(10)},
        covered={"late": D(10)},
        paid_sources={},
        scale=2,
        refill=D(8),
    )
    assert [p.new_due for p in result.periods] == [0, 0, 0, 0]
    # Resuming payments does not create the cash missing on the original due date.
    assert result.periods[0].opening_cash == 0
    assert [p.arrears for p in result.periods] == [30, 30, 30, 30]
    assert [p.oldest_days for p in result.periods] == [12, 15, 18, 21]
    assert [p.settled_holds for p in result.periods] == [10, 0, 0, 0]
    assert result.final_arrears.total == 30 and not result.relapse_during_recovery
    assert result.periods_to_restore == "0" and result.periods[-1].closing == 100


@pytest.mark.parametrize("freeze,relapse", [(0, 0), (5, 0), (2, 3), (2, 1), (1, 5)])
def test_distress_schedule_requires_a_real_interval_between_shocks(
    freeze: int, relapse: int
) -> None:
    with pytest.raises(DomainError):
        recurring_distress(
            [payment("xy", "x", "y", 0, "30")],
            start=DAY,
            waves=4,
            freeze=freeze,
            relapse=relapse,
            stops={"x"},
            active=set("xy"),
            groups={},
            rules=ReserveRules(D(100), D(10), D(50), D(50), 2),
            target=D(100),
            balance=D(100),
            holds={},
            spent={},
            covered={},
            paid_sources={},
            scale=2,
            refill=D(0),
        )


def test_compare_distress_matches_calendars_and_separates_overdue_stock_from_turnover() -> None:
    report = compare_distress(generate(42, 50, 27)[1])
    assert report["cases"] >= 8
    summary = report["summary"]
    worst = report["worst"]
    assert isinstance(summary, dict) and isinstance(worst, dict)
    assert summary["relapse"]["during_recovery"] > 0
    assert summary["prolonged"]["during_recovery"] == 0
    assert summary["no_refill"]["during_recovery"] == 0
    assert summary["no_refill"]["without_recovery"] > 0
    assert summary["cashless"]["end_arrears"] > summary["relapse"]["end_arrears"]
    assert (
        summary["pause_credit"]["deferred"] + summary["pause_credit"]["admitted"]
        == summary["relapse"]["admitted"]
    )
    assert summary["relapse"]["min_balance"] >= 15
    assert len(worst["relapse"]["periods"]) == 5
    assert worst["relapse"]["periods"][:3] == worst["prolonged"]["periods"][:3]
    assert worst["relapse"]["periods"][-1]["arrears"] == worst["relapse"]["final_arrears"]["total"]
    assert all(row["paid"] == 0 for row in worst["no_reserve"]["periods"])


def test_pause_only_hypothetical_future_credit_to_delinquent_groups() -> None:
    result = recurring_distress(
        [payment("a", "x", "y", 0, "10"), payment("b", "w", "z", 0, "5")],
        start=DAY,
        waves=3,
        freeze=1,
        relapse=0,
        stops={"x"},
        active=set("xywz"),
        groups={"x": "w", "w": "w"},
        rules=ReserveRules(D(50), D(5), D(20), D(30), 2),
        target=D(50),
        balance=D(0),
        holds={},
        spent={},
        covered={},
        paid_sources={},
        scale=2,
        refill=D(0),
        pause_credit=True,
    )
    assert [p.deferred for p in result.periods] == [0, 15, 0]
    assert [p.new_due for p in result.periods] == [15, 0, 15]
    assert result.periods[1].old_paid == 15
    assert result.periods[2].arrears == 15


def test_twelve_periods_conserve_every_step_with_paid_sources_and_indivisible_debt() -> None:
    rules = ReserveRules(D(10), D(1), D(3), D(4), 3, AdaptiveRules(2, D(20), D(6), D(7)))
    book = [
        payment("past", "a", "c", -10, "4.25"),
        payment("new", "a", "c", 0, "5.01"),
        payment("other", "b", "d", 0, "2.20"),
        payment("bulk", "c", "d", 1, "5.25", False),
        payment("end", "d", "a", 2, "2.75"),
    ]

    def run(rows: list[Payment]) -> DistressReport:
        return recurring_distress(
            rows,
            start=DAY,
            waves=12,
            freeze=3,
            relapse=6,
            stops={"a"},
            active=set("abcd"),
            groups={"a": "a", "b": "a"},
            rules=rules,
            target=D(20),
            balance=D("14.10"),
            holds={"c": D("1.50")},
            spent={"c": D("2.50")},
            covered={"past": D("2.50")},
            paid_sources={"past": D(1)},
            scale=2,
            refill=D("0.01"),
            cashless=True,
        )

    path = run(book)
    assert path == run(book[::-1])
    assert path.periods[0].opening_cash == D(1)
    assert path.periods[0].settled_holds == D("1.50")
    assert sum(w.paid for w in path.periods) <= D("9.50")
    for w in path.periods:
        assert w.opening + w.inflow + w.opening_cash == w.closing + w.closing_cash
        assert w.closing >= D(1)
        assert w.before_support >= w.arrears
        assert w.arrears == w.old_unpaid + w.new_unpaid
        assert w.new_due == w.new_paid + w.new_unpaid
        assert w.opening_arrears == w.old_paid + w.old_unpaid
    assert sum(m.amount for m in path.final_arrears.members) == path.periods[-1].arrears
