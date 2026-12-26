from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from random import Random

import pytest

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.clearing.stress.liquidity import compare_liquidity
from cooperative_clearing.modules.clearing.stress.market import generate
from cooperative_clearing.modules.risk.domain.liquidity import LiquidityLine, liquidity_lines
from cooperative_clearing.shared.domain.errors import DomainError


def test_equal_volume_and_equal_funding_benchmarks() -> None:
    result = compare_liquidity(generate(42, 100, 27)[1])
    books = result["scenarios"]
    assert isinstance(books, dict)
    assert books["matched_25"]["accepted"] == books["dynamic_25"]["accepted"] == 505
    assert books["matched_25"]["orders"] == books["dynamic_25"]["orders"] == 20
    assert (
        books["matched_25"]["max_secondary"] == 145 and books["dynamic_25"]["max_secondary"] == 148
    )
    assert all(b["accepted"] + b["declined"] == result["offered"] for b in books.values())
    reserve = result["reserve_trial_static_book"]
    assert isinstance(reserve, dict)
    assert reserve["additional"] == 3550 and reserve["recipients"] == 83
    assert reserve["uniform_spreading_stops"] == 68 and reserve["targeted_spreading_stops"] == 0


def pay(key: str, day: int, amount: str, late: bool = False) -> Payment:
    return Payment(
        key, key[0], key[1], date(2030, 1, 1) + timedelta(days=day), Decimal(amount), late
    )


def test_loss_of_one_source_groups_receipts_and_respects_deadlines() -> None:
    rows = [
        pay("AB1", 0, "25"),
        pay("AB2", 0, "35"),
        pay("CB", 0, "40"),
        pay("DB", 1, "100"),
        pay("BE", 1, "90"),
    ]
    (line,) = liquidity_lines(
        rows,
        {"B": Decimal(110)},
        {"B": Decimal(80)},
        debt_limit=Decimal(200),
        weight_bps=2500,
        scale=2,
    )
    assert line.opening == 0 and line.stressed == 50
    assert line.required == 70 and line.ceiling == 120 and line.available == 10
    rows[2] = replace(rows[2], delayed=True)
    (late,) = liquidity_lines(
        rows,
        {"B": Decimal(110)},
        {"B": Decimal(80)},
        debt_limit=Decimal(200),
        weight_bps=2500,
        scale=2,
    )
    assert late.opening == 30 and late.stressed == 90 and late.required == 110
    assert late.available == 0 and late.excess == 30


def test_chain_counts_downstream_shortfalls_not_turnover_and_caps_deduction() -> None:
    rows = [pay("AB", 0, "40.01"), pay("BC", 1, "40.01"), pay("CD", 2, "20"), pay("EF", 0, "40.01")]
    gross = {"A": Decimal("40.01"), "B": Decimal("40.01"), "C": Decimal(20), "E": Decimal("40.01")}
    budgets = dict.fromkeys(gross, Decimal(100))
    with localcontext(prec=5):
        lines = liquidity_lines(
            rows[::-1], gross, budgets, debt_limit=Decimal(100), weight_bps=2500, scale=2
        )
    a, b, c, e = lines
    assert a.member_id == "A" and a.affected == 2 and a.impact == Decimal("60.01")
    assert a.deduction == Decimal("15.01") and a.available == Decimal("44.98")
    assert b.impact == 20 and b.available == Decimal("54.99")
    assert c.impact == e.impact == 0 and e.available == Decimal("59.99")
    (cap,) = liquidity_lines(
        rows,
        {"A": gross["A"]},
        {"A": Decimal(50)},
        debt_limit=Decimal(50),
        weight_bps=10000,
        scale=2,
    )
    assert cap.deduction == 50 and cap.ceiling == cap.available == 0 and cap.excess == gross["A"]


def test_no_automatic_credit_for_missing_expired_zero_or_overdue_lines() -> None:
    rows = [pay("AB", 0, "35", True)]
    gross = {"A": Decimal(35), "B": Decimal(5), "C": Decimal(0)}
    budgets = {"A": Decimal(60), "B": Decimal(0)}

    def review(expired: bool) -> list[LiquidityLine]:
        return liquidity_lines(
            rows, gross, budgets, debt_limit=Decimal(100), weight_bps=100, scale=0, expired=expired
        )

    assert {r.reason for r in review(False)} == {"UNASSIGNED", "ZERO_BUDGET", "OVERDUE"}
    assert all(r.available == 0 for r in review(False))
    assert all(r.ceiling == 0 and r.reason == "EXPIRED" for r in review(True))
    with pytest.raises(DomainError, match="LIQUIDITY_INCONSISTENT"):
        liquidity_lines(
            rows, {"A": Decimal(34)}, budgets, debt_limit=Decimal(100), weight_bps=100, scale=0
        )


def test_proposed_deal_can_tighten_but_never_fund_its_own_line() -> None:
    rows = [pay("BC", 1, "80")]
    before = {"A": Decimal(0)}
    (line,) = liquidity_lines(
        rows,
        before,
        {"A": Decimal(100)},
        debt_limit=Decimal(100),
        weight_bps=5000,
        scale=2,
        proposed=(pay("AB", 0, "80"),),
    )
    assert line.impact == 80 and line.available == 60 and line.gross == 0
    # Two proposed receipts to B must not free any existing capacity.
    (line,) = liquidity_lines(
        rows,
        {"B": Decimal(80)},
        {"B": Decimal(80)},
        debt_limit=Decimal(100),
        weight_bps=5000,
        scale=2,
        proposed=(pay("AB", 0, "80"), pay("EB", 0, "80")),
    )
    assert line.available == 0 and line.required == 80


def test_worst_prefix_equals_exhaustive_loss_of_one_counterparty() -> None:
    rng = Random(151)
    for _ in range(40):
        rows = []
        for i in range(38):
            a, b = rng.sample("ABCDE", 2)
            rows.append(pay(f"{a}{b}{i}", rng.randrange(5), str(rng.randrange(1, 9)), i % 11 == 0))
        gross = dict.fromkeys("ABCDE", Decimal(1000))
        result = liquidity_lines(
            rows, gross, gross, debt_limit=Decimal(1000), weight_bps=2000, scale=0
        )
        assert result == liquidity_lines(
            rows[::-1], gross, gross, debt_limit=Decimal(1000), weight_bps=2000, scale=0
        )
        for row in result:
            m = row.member_id
            worst = max(
                sum(p.amount for p in rows if p.payer == m and p.deadline <= d)
                - sum(
                    p.amount
                    for p in rows
                    if p.recipient == m and not p.delayed and p.payer != lost and p.deadline < d
                )
                for lost in gross
                for d in {p.deadline for p in rows}
            )
            assert row.stressed == max(0, worst)
            assert row.opening <= row.stressed <= row.required <= row.gross
            assert 0 <= row.ceiling <= 1000
