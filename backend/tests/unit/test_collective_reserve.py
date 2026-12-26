"""Liquidity reserve invariants on joint, overlapping and indivisible shocks."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from itertools import permutations

import pytest

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.clearing.stress.market import generate
from cooperative_clearing.modules.clearing.stress.reserve import compare_reserve
from cooperative_clearing.modules.risk.domain.reserve import (
    ReserveRules,
    ReserveTrial,
    related_components,
    reserve_trial,
    suggested_contributions,
)
from cooperative_clearing.shared.domain.errors import DomainError

RULES = ReserveRules(D("100"), D("10"), D("35"), D("50"), 14)


def flow(payer: str, recipient: str, day: int, amount: str, *, late: bool = False) -> Payment:
    return Payment(payer + recipient, payer, recipient, date(2035, 1, day), D(amount), late)


def trial(
    book: list[Payment],
    *,
    budget: str = "90",
    stops: set[str] | None = None,
    links: tuple[tuple[str, str], ...] = (),
    spent: dict[str, D] | None = None,
    covered: dict[str, D] | None = None,
    rules: ReserveRules | None = RULES,
    scale: int = 2,
    opening: dict[str, D] | None = None,
) -> ReserveTrial:
    return reserve_trial(
        book,
        active={p.payer for p in book} | {p.recipient for p in book},
        groups=related_components(links),
        stops=stops or set(),
        rules=rules,
        available=D(budget),
        scale=scale,
        spent=spent or {},
        covered=covered or {},
        opening=opening,
    )


def test_transitive_shock_existing_delays_and_the_same_debt_once() -> None:
    book = [
        flow("a", "b", 1, "10", late=True),
        flow("x", "b", 1, "10"),
        flow("b", "c", 2, "20"),
        flow("c", "d", 3, "20"),
    ]
    links = (("a", "q"), ("x", "q"))
    result = trial(book, stops={"x", "a"}, links=links, budget="9")
    assert result.stopped == ["a", "q", "x"]
    assert result.direct == 20 and result.secondary_before == 40
    assert result.secondary_after == 22 and result.need == 20
    assert result.grants[0].sources == {"ab": D(9)}
    for order in permutations(book):
        assert trial(list(order), stops={"a"}, links=links, budget="9") == result
    assert trial(book, links=links, stops={"a"}).secondary_after == 0
    # A personal cushion against either one of the two lost suppliers is insufficient.
    cash = {"a": D(10), "x": D(10), "b": D(10), "c": D(0), "d": D(0)}
    assert trial(book, opening=cash, stops={"x", "a"}).allocated == 10
    assert trial(book, opening=cash).allocated == 0


def test_same_day_and_later_losses_do_not_fund_an_earlier_claim() -> None:
    book = [
        flow("a", "b", 1, "10", late=True),
        flow("b", "d", 1, "10"),
        flow("b", "c", 2, "6"),
        flow("e", "b", 3, "40", late=True),
    ]
    report = trial(book)
    assert report.need == 6 and report.grants[0].sources == {"ab": D(6)}
    assert trial(book, links=(("b", "e"),)).grants[0].reason == "EXCLUDED"
    prior = trial(book, covered={"ab": D(4)}, spent={"b": D(4)})
    assert prior.allocated == 2 and prior.grants[0].covered == 4
    assert prior.secondary_paid == 6 and prior.secondary_before == 2
    assert trial(book, rules=None, budget="0").allocated == 0


def test_rounding_group_limits_and_carry_forward() -> None:
    book = [p for m in "bcd" for p in (flow("a", m, 1, "40", late=True), flow(m, "z", 2, "40"))]
    links = (("b", "c"),)
    full = trial(book, links=links)
    assert [r.amount for r in full.grants] == [25, 25, 35]
    limited = trial(book, links=links, spent={"b": D(32), "d": D(31)})
    assert [r.amount for r in limited.grants] == [D("1.42"), D("16.58"), 4]
    assert [r.reason for r in limited.grants] == ["GROUP_CAP", "GROUP_CAP", "MEMBER_CAP"]
    assert limited.allocated == 22
    assert limited.cap_shortfall == 98 and limited.budget_shortfall == 0
    both = trial(book, links=links, budget="60")
    assert (both.excluded_need, both.cap_shortfall, both.budget_shortfall) == (D(0), D(35), D(25))
    assert both.allocated + both.cap_shortfall + both.budget_shortfall == both.need
    excluded = trial(book, links=(*links, ("a", "b")))
    assert excluded.excluded_need == 80 and excluded.allocated == 35
    for n in range(1, 130):
        available = D(n) / 100
        r = trial(book, links=links, budget=str(available))
        assert r.allocated == available
        assert all(x.amount.as_tuple().exponent == -2 and x.amount <= x.gap for x in r.grants)
    tiny = trial(book, links=links, budget="0.01")
    assert [r.amount for r in tiny.grants] == [D("0.01"), 0, 0]
    with pytest.raises(DomainError):
        trial(book, budget="0.001")


def test_indivisible_debt_does_not_show_a_fictitious_partial_improvement() -> None:
    book = [
        flow("a", "b", 1, "10", late=True),
        replace(flow("b", "c", 2, "10"), partial_allowed=False),
    ]
    report = trial(book, budget="9.99")
    assert report.secondary_before == report.secondary_after == 10
    assert trial(book, budget="10").secondary_after == 0
    with pytest.raises(DomainError):
        trial(book, stops={"c"})


def test_voluntary_topups_are_exact_and_credit_earlier_contributors() -> None:
    active = {"a", "b", "c"}
    assert suggested_contributions(active, {"a": D("100")}, D("1.03"), 2) == {
        "b": D("0.52"),
        "c": D("0.51"),
    }
    assert suggested_contributions(active, {"a": D("2")}, D("7"), 2) == {
        "a": D(1),
        "b": D(3),
        "c": D(3),
    }
    assert not suggested_contributions(set(), {}, D(1), 2)
    with localcontext(prec=80):
        large = D("99999999999999999999999999.999999999999")
        assert sum(suggested_contributions(active, {}, large, 12).values()) == large
        tiny = D("0.000000000001")
        assert suggested_contributions(active, {}, tiny, 12) == {"a": tiny}


@pytest.mark.parametrize(
    "rules",
    [
        replace(RULES, protected_floor=D(100)),
        replace(RULES, protected_floor=D(-1)),
        replace(RULES, group_cap=D(34)),
        replace(RULES, member_cap=D("0.001")),
        replace(RULES, horizon_days=0),
        replace(RULES, group_cap=D(101)),
    ],
)
def test_policy_boundaries(rules: ReserveRules) -> None:
    with pytest.raises(DomainError):
        rules.validate(2)


def test_seeded_joint_defaults_have_a_larger_tail_than_the_local_circles() -> None:
    result = compare_reserve(generate(42, 100, 27)[1])
    circles = result["circles"]
    pairs = result["connected_pairs"]
    assert isinstance(circles, dict) and isinstance(pairs, dict)
    assert circles["cases"] == 25 and circles["max_need"] == 20
    assert pairs["cases"] == 211 and pairs["max_need"] == 77
    assert pairs["spreading_without"] == 120 and pairs["spreading_limited"] == 12
    assert pairs["spreading_larger_fund"] == 12
    assert pairs["spreading_relaxed_caps"] == pairs["spreading_both_controls"] == 2
    assert pairs["max_secondary_limited"] == 26 and pairs["max_secondary_full"] == 0
    assert len(pairs["worst_by_secondary"]["stopped"]) == 8
    assert pairs["worst_by_secondary"]["allocated"] == 60
    assert pairs["worst_by_secondary"]["direct"] == 2090
