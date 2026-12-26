from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, localcontext
from random import Random

import pytest

from cooperative_clearing.modules.clearing.domain.early_warning import (
    Payment,
    marginal_bilateral,
    trace_payments,
)
from cooperative_clearing.modules.clearing.stress.benchmark import POLICY, entry
from cooperative_clearing.modules.clearing.stress.dependencies import compare_dependencies
from cooperative_clearing.modules.clearing.stress.market import generate
from cooperative_clearing.shared.domain.errors import DomainError

START = date(2030, 1, 1)
ZERO = Decimal(0)


def payment(edge: str, day: int, amount: str, *, late: bool = False) -> Payment:
    return Payment(edge, edge[0], edge[1], START + timedelta(days=day), Decimal(amount), late)


def test_missed_receipt_propagates_only_after_the_due_day() -> None:
    rows = [payment("AB", 0, "100", late=True), payment("BC", 1, "90"), payment("CD", 2, "60")]
    result = trace_payments(rows, buffer=ZERO)
    assert result.direct == result.delayed == 100
    assert result.secondary == 150 and result.affected == 2
    assert result.members[0].member_id == "B" and result.members[0].largest_missing_from == "A"
    assert result.members[1].first_shortfall == START + timedelta(days=2)
    assert trace_payments(rows[::-1], buffer=ZERO) == result
    same_day = [replace(p, deadline=START) for p in rows]
    assert trace_payments(same_day, buffer=ZERO).secondary == 0
    buffered = trace_payments(rows, buffer=Decimal(40))
    assert buffered.direct == 100 and buffered.secondary == 50 and buffered.affected == 1
    assert trace_payments(rows, buffer=Decimal(90)).secondary == 0
    with pytest.raises(DomainError, match="PAYMENT_SCENARIO_INVALID"):
        trace_payments(rows, buffer=ZERO, opening={"A": Decimal(1)})


def test_one_missing_unit_can_block_an_entire_indivisible_payment() -> None:
    rows = [payment("AB", 0, "1", late=True), payment("BC", 1, "100"), payment("CD", 2, "100")]
    assert trace_payments(rows, buffer=ZERO).secondary == 2
    rows[1] = replace(rows[1], partial_allowed=False)
    report = trace_payments(rows, buffer=ZERO)
    assert report.direct == 1 and report.secondary == 200
    assert report.indivisible == report.members[0].indivisible == 100
    assert report.members[0].missing_receipts == 1 and report.members[1].missing_receipts == 100
    assert trace_payments(rows, buffer=Decimal(1)).secondary == 0


def test_split_payments_shared_payer_and_cycles_never_reuse_a_receipt() -> None:
    rows = [
        payment("AB", 0, "70.01"),
        payment("BC", 1, "50.01"),
        payment("BD", 1, "20"),
        payment("CA", 2, "20"),
        payment("AC", 3, "10"),
    ]
    assert trace_payments(rows, buffer=ZERO).secondary == 0
    stress = trace_payments(rows, buffer=ZERO, stop_largest=True)
    assert stress.stopped_member_id == "A" and stress.direct == Decimal("80.01")
    assert stress.secondary == Decimal("90.01")
    overlap = trace_payments(
        [replace(rows[0], delayed=True), *rows[1:]], buffer=ZERO, stop_member="A"
    )
    assert overlap.direct == stress.direct and overlap.secondary == stress.secondary
    assert trace_payments([], buffer=ZERO, stop_largest=True).members == []


def test_only_new_bilateral_capacity_counts() -> None:
    claims = (entry("BA", "B", "A", 70), entry("AB", "A", "B", 60))
    draft = entry("~draft", "A", "B", 40)
    assert marginal_bilateral(claims, draft, POLICY) == 10
    assert marginal_bilateral(claims, replace(draft, risk_limit=Decimal(4)), POLICY) == 4
    for row in (
        replace(claims[0], disputed=True),
        replace(claims[0], frozen=True),
        replace(claims[0], partial_allowed=False),
    ):
        assert marginal_bilateral((row,), draft, POLICY) == 0
    assert marginal_bilateral(claims, draft, replace(POLICY, max_iterations=1)) == 0
    with pytest.raises(DomainError):
        marginal_bilateral((*claims, entry("CA", "C", "A", 100)), draft, POLICY)
    with pytest.raises(DomainError):
        marginal_bilateral(claims, replace(draft, unit_id="another"), POLICY)


def test_no_money_created_by_rounding_or_repeated_rows() -> None:
    amount = "99999999999999999999999999.123456789012"
    rows = [payment("AB", 0, amount, late=True), payment("BC", 1, amount)]
    with localcontext(prec=8):
        assert trace_payments(rows, buffer=ZERO).secondary == Decimal(amount)
    for invalid in ([*rows, rows[0]], [payment("AA", 0, "2")], [payment("AB", 0, "0")]):
        with pytest.raises(DomainError):
            trace_payments(invalid, buffer=ZERO)
    with pytest.raises(DomainError):
        trace_payments(rows, buffer=Decimal("-1"))
    with pytest.raises(DomainError):
        trace_payments(rows, buffer=ZERO, stop_member="unknown")


def test_network_conservation_on_random_schedules() -> None:
    rng = Random(42)
    for _ in range(80):
        rows = []
        for i in range(75):
            a, b = rng.sample("ABCDEFGH", 2)
            rows.append(payment(f"{a}{b}{i}", rng.randrange(7), str(rng.randint(1, 40))))
        assert trace_payments(rows, buffer=ZERO).secondary == 0
        stress = trace_payments(rows, buffer=ZERO, stop_largest=True)
        rng.shuffle(rows)
        assert stress == trace_payments(rows, buffer=ZERO, stop_largest=True)
        assert stress.direct + stress.secondary == sum(r.missing_receipts for r in stress.members)
        assert (
            stress.secondary
            >= trace_payments(rows, buffer=Decimal(15), stop_largest=True).secondary
        )


def test_same_market_more_offsets_can_still_increase_the_worst_cascade() -> None:
    _, tape = generate(42, 100, 27)
    result = compare_dependencies(tape)
    old, new = result["original"], result["guided"]
    assert isinstance(old, dict) and isinstance(new, dict)
    assert old["volume"] == new["volume"] == 25308
    assert old["weekly_offsets_total"] == 9271 and new["weekly_offsets_total"] == 20557
    assert (old["max_secondary_equal_cash"], new["max_secondary_equal_cash"]) == (268, 326)
    assert old["single_stops"] == new["single_stops"] == 100
