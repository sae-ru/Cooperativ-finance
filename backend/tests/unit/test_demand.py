"""Paired, capacity-constrained purchases and displacement on a closed cash ledger."""

from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.demand import Search, Switch, optimize
from cooperative_clearing.shared.domain.errors import DomainError

DAY = date(2032, 1, 1)


def pay(key: str, payer: str, recipient: str, amount: int, day: int = -1) -> Payment:
    return Payment(key, payer, recipient, DAY + timedelta(days=day), D(amount), day < 0)


def move(key: str, quantity: int, amount: int, source: str = "s") -> Switch:
    return Switch(pay(key, "buyer", source, amount, 0), "maker", D(quantity), ("factory", "truck"))


def test_shared_capacity_requires_global_selection_and_an_improvement_in_real_cash() -> None:
    choices = [move("big", 5, 9), move("b", 3, 7), move("c", 3, 6)]
    book = [pay("old", "maker", "buyer", 30)]

    def solve(options: list[Switch], truck: int) -> Search:
        return optimize(
            book,
            options,
            {"factory": D(6), "truck": D(truck)},
            {"buyer": D(22)},
            DAY,
            DAY + timedelta(days=2),
            max_loss_bps=6000,
        )

    result = solve(choices, 6)
    assert result.best.chosen == ["b", "c"]
    assert result.best.repaid == 13 and result.best.arrears == 17
    assert result.best.lost == {"s": D(13)}
    assert result.best.used == {"factory": D(6), "truck": D(6)}
    assert result.checked == 8 and result.over_capacity == 3
    assert result.best == solve(choices[::-1], 6).best
    assert solve(choices, 5).best.chosen == ["big"]
    assert solve(choices, 2).best == result.baseline
    assert choices[0].order.recipient == "s" and book[0].amount == 30


def test_supplier_and_indirect_chain_are_protected_even_if_total_debt_falls() -> None:
    book = [
        pay("old", "maker", "buyer", 10),
        pay("out", "s", "next", 3, 1),
        pay("chain", "next", "z", 3, 2),
    ]
    result = optimize(
        book,
        [move("a", 1, 10)],
        {"factory": D(1), "truck": D(1)},
        {"buyer": D(10)},
        DAY,
        DAY + timedelta(days=2),
        max_loss_bps=10000,
    )
    assert result.capacity_only.arrears == 6 < result.baseline.arrears
    assert result.capacity_only.shifted == 6 and result.capacity_only.new_debtors == 2
    assert set(result.capacity_only.impact) == {"s", "next"}
    assert result.capacity_only.impact["next"].extra_debt == 3
    assert result.capacity_only.impact["s"].late == 1
    assert result.best == result.baseline and result.unsafe == 1


def test_late_replacement_income_cannot_hide_a_missed_intermediate_payment() -> None:
    book = [
        pay("old", "maker", "buyer", 10),
        pay("out", "s", "next", 3, 1),
        pay("late", "other", "s", 3, 2),
    ]
    result = optimize(
        book,
        [move("a", 1, 10)],
        {"factory": D(1), "truck": D(1)},
        {"buyer": D(10), "other": D(3)},
        DAY,
        DAY + timedelta(days=4),
        max_loss_bps=10000,
    )
    assert result.capacity_only.arrears == result.capacity_only.shifted == 0
    assert result.capacity_only.delayed_payments == 1
    assert result.capacity_only.impact["s"].extra_debt == 0
    assert result.capacity_only.impact["s"].late == 1
    assert result.best == result.baseline


def test_no_assumed_income_no_self_supply_or_duplicate_keys_and_no_promise_of_offset() -> None:
    book = [pay("old", "maker", "buyer", 6)]
    swap = move("a", 1, 10)
    for cash, limit, days in [(0, 10000, 2), (10, 9999, 2), (10, 10000, 0)]:
        result = optimize(
            book,
            [swap],
            {"factory": D(1), "truck": D(1)},
            {"buyer": D(cash)},
            DAY,
            DAY + timedelta(days=days),
            max_loss_bps=limit,
        )
        assert not result.best.chosen
    for orders in (
        [swap, swap],
        [move("s", 1, 10, "buyer")],
        [move("s", 0, 10)],
        [move(str(i), 1, 1) for i in range(7)],
    ):
        with pytest.raises(DomainError):
            optimize(book, orders, {"factory": D(1), "truck": D(1)}, {}, DAY, DAY, max_loss_bps=0)


def test_capacity_experiment_uses_identical_opening_balances_for_each_comparison() -> None:
    from cooperative_clearing.modules.clearing.stress.demand import compare_demand
    from cooperative_clearing.modules.clearing.stress.market import generate

    tape = generate(42, 50, 27)[1]
    report = compare_demand(tape)
    strict = compare_demand(tape, max_loss_bps=0, spare_batches=2)
    assert report["cases"] >= 8
    for mode in ("relapse", "cashless"):
        outcomes = report[mode]
        assert strict[mode]["protected"]["lost"] == 0
        assert strict[mode]["baseline"] == outcomes["baseline"]
        assert strict[mode]["unconstrained"]["arrears"] == outcomes["unconstrained"]["arrears"]
        assert not any(row["blocked_capacity"] for row in strict[mode + "_cases"])
        assert sum(path["blocked_capacity"] for path in report[mode + "_cases"]) > 0
        assert outcomes["protected"]["arrears"] <= outcomes["baseline"]["arrears"]
        assert outcomes["protected"]["delayed_payments"] == outcomes["protected"]["shifted"] == 0
        assert outcomes["protected"]["overloaded"] == outcomes["capacity_only"]["overloaded"] == 0
        assert outcomes["protected"]["new_debtors"] == 0
