"""Reference enumeration, coverage gates and carry-over across repeated crises."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from itertools import combinations
from random import Random

import pytest

from cooperative_clearing.modules.clearing.domain.early_warning import Payment, trace_payments
from cooperative_clearing.modules.clearing.stress.market import generate
from cooperative_clearing.modules.clearing.stress.recovery import (
    ADAPTIVE,
    Period,
    compare_recovery,
    replay,
)
from cooperative_clearing.modules.risk.domain.adaptive_reserve import (
    ReserveAdjustment,
    assess_reserve,
    portfolio_peak,
)
from cooperative_clearing.modules.risk.domain.reserve import (
    ZERO,
    AdaptiveRules,
    ReserveRules,
    ReserveTrial,
    related_components,
    reserve_trial,
)
from cooperative_clearing.modules.risk.domain.reserve_sequence import ReserveSequence, repeat_shock
from cooperative_clearing.shared.domain.errors import DomainError

PLAN = AdaptiveRules(2, D(225), D(90), D(135))
RULE = ReserveRules(D(75), D(15), D(30), D(45), 14, PLAN)
MEMBERS = set("abc")


def book(*, late: bool = True, partial: bool = True) -> list[Payment]:
    return [
        Payment("ab", "a", "b", date(2030, 1, 1), D(60), late),
        Payment("bc", "b", "c", date(2030, 1, 2), D(60), False, partial),
    ]


def assess(
    cash: str,
    *,
    rules: ReserveRules = RULE,
    simulated: bool = False,
    partial: bool = True,
    reserved: int = 0,
    history: int = 0,
) -> tuple[ReserveTrial, ReserveAdjustment]:
    trial, control = assess_reserve(
        book(late=not simulated, partial=partial),
        active=MEMBERS,
        groups={},
        stops={"a"} if simulated else set(),
        rules=rules,
        balance=D(cash),
        held=D(reserved),
        spent={"b": D(history)},
        covered={"ab": D(history)},
        scale=2,
    )
    assert control is not None
    return trial, control


def test_peak_matches_independent_enumeration_including_overlap_and_prior_cash() -> None:
    rng = Random(42)
    members = set("abcdefg")
    groups = related_components((("a", "b"), ("d", "e"), ("e", "f")))

    def group(m: str) -> str:
        return groups.get(m, m)

    for _ in range(65):
        payments = []
        for index in range(rng.randint(1, 35)):
            a, b = rng.sample(sorted(members), 2)
            payments.append(
                Payment(
                    str(index),
                    a,
                    b,
                    date(2030, 1, rng.randint(1, 6)),
                    D(rng.randint(1, 40)) / 10,
                    bool(rng.randrange(2)),
                    bool(rng.randrange(2)),
                )
            )
        renewed = [replace(p, delayed=False) for p in payments]
        opening = {
            r.member_id: r.opening_required + D(rng.randrange(12)) / 10
            for r in trace_payments(renewed, buffer=ZERO).members
        }
        sources = {group(p.payer) for p in payments}
        scenarios = [{g} for g in sources] + [
            {a, b}
            for a, b in combinations(sources, 2)
            if any({group(p.payer), group(p.recipient)} == {a, b} for p in payments)
        ]
        peak = portfolio_peak(payments, members, groups, opening)
        assert peak == portfolio_peak(payments[::-1], members, groups, opening)
        found = {}
        for scenario in scenarios:
            impact = reserve_trial(
                renewed,
                active=members,
                groups=groups,
                stops=scenario,
                rules=RULE,
                available=ZERO,
                spent={},
                covered={},
                scale=2,
                opening=opening,
            )
            found[tuple(sorted(scenario))] = impact.need - impact.excluded_need
        assert peak.scenarios == len(scenarios)
        assert max(found.values()) == peak.amount
        if peak.amount:
            assert found[tuple(peak.groups)] == peak.amount


def test_target_tracks_current_gap_holds_and_payments_without_fictitious_cash() -> None:
    dry, control = assess("0")
    assert (control.current_need, control.future_buffer, control.effective_target) == (
        D(60),
        D(120),
        D(195),
    )
    assert dry.allocated == 0
    trial, control = assess("105")
    assert trial.allocated == 60 and trial.secondary_after == 0 and control.extra_allocation == 30
    assert trial.grants[0].sources == {"ab": D(60)}
    held, pending = assess("105", reserved=60, history=60)
    assert pending.current_need == 0 and pending.raw_target == control.raw_target
    paid, settled = assess("45", history=60)
    assert settled.raw_target == 135 and settled.raw_target - D(45) == pending.raw_target - D(105)
    assert paid.allocated == held.allocated == 0
    low = replace(RULE, adaptive=replace(PLAN, target_ceiling=D(150)))
    _, limited = assess("105", rules=low)
    assert limited.above_ceiling == 45 and limited.effective_target == 150
    _, stress = assess("105", simulated=True)
    assert stress.current_need == 0 and stress.raw_target == 135


def test_headroom_rounds_down_keeps_base_and_rejects_unhelpful_indivisible_extension() -> None:
    poor, low = assess("45")
    assert poor.allocated == low.member_cap == 30
    mid, control = assess("66.01")
    assert control.member_cap == D("40.50") and mid.allocated == D("40.50")
    assert control.group_cap == D("60.75")
    assert mid.allocated == control.extra_allocation + control.base_allocation
    bad, blocked = assess("66.01", partial=False)
    assert blocked.state == "NO_GAIN" and bad.allocated == 30 and bad.secondary_after == 60
    full, allowed = assess("105", partial=False)
    assert allowed.state == "EXTENDED" and full.secondary_after == 0 and full.allocated == 60
    below, _ = assess("12")
    assert below.allocated == 0


def test_wave_reconciliation_preserves_first_hold_and_respects_lifetime_caps() -> None:
    original = {"b": D(20)}
    trial, control = assess("135", simulated=True, reserved=20, history=20)

    def path(rate: str) -> ReserveSequence:
        return repeat_shock(
            book(late=False),
            trial,
            control,
            count=4,
            refill=D(rate),
            rules=RULE,
            active=MEMBERS,
            groups={},
            balance=D(135),
            held=D(20),
            spent=original,
            scale=2,
        )

    depleted = path("0")
    assert depleted.periods_to_restore is None
    assert [w.settled_holds for w in depleted.waves] == [20, 0, 0, 0]
    assert sum(w.paid for w in depleted.waves) <= 70
    assert depleted.waves[0].paid == 40
    for previous, current in zip(depleted.waves[:-1], depleted.waves[1:], strict=True):
        assert current.opening == previous.closing and current.inflow == 0
    recovering = path("10")
    assert recovering.periods_to_restore == str(
        (int(recovering.restoration_gap * 100) + 999) // 1000
    )
    assert all(
        w.closing == w.opening + w.inflow - w.paid - w.settled_holds for w in recovering.waves
    )
    assert original == {"b": D(20)}
    with pytest.raises(DomainError):
        path("0.001")


@pytest.mark.parametrize(
    "plan",
    [
        replace(PLAN, future_waves=0),
        replace(PLAN, future_waves=13),
        replace(PLAN, target_ceiling=D("224.999")),
        replace(PLAN, target_ceiling=D("74")),
        replace(PLAN, member_ceiling=D(29)),
        replace(PLAN, group_ceiling=D(89)),
        replace(PLAN, group_ceiling=D(226)),
    ],
)
def test_approved_range_is_mandatory(plan: AdaptiveRules) -> None:
    with pytest.raises(DomainError):
        replace(RULE, adaptive=plan).validate(2)


def test_replenishment_is_capped_and_cannot_reset_usage_or_create_a_transfer() -> None:
    payments = book(late=False)
    initial, adjustment = assess("135", simulated=True)
    result = repeat_shock(
        payments,
        initial,
        adjustment,
        count=12,
        refill=D("999"),
        rules=RULE,
        active=MEMBERS,
        groups={},
        balance=D("135"),
        held=ZERO,
        spent={},
        scale=2,
    )
    assert result.periods_to_restore == "0"
    assert result.restoration_target == result.waves[-1].closing == D(135)
    assert result.waves[1].inflow == result.waves[0].paid == D(60)
    assert sum(w.paid for w in result.waves) <= PLAN.member_ceiling
    assert result.waves[-1].paid == 0 and result.waves[-1].secondary_after == D(60)

    # The base pass proposes a partial grant that cannot settle an indivisible debt.
    trial, limits = assess("66.01", simulated=True, partial=False)
    stalled = repeat_shock(
        book(late=False, partial=False),
        trial,
        limits,
        count=2,
        refill=D("0.01"),
        rules=RULE,
        active=MEMBERS,
        groups={},
        balance=D("66.01"),
        held=ZERO,
        spent={},
        scale=2,
    )
    assert trial.allocated == D(30)
    assert all(not w.paid and w.secondary_before == w.secondary_after for w in stalled.waves)
    assert stalled.restoration_gap == D("68.98") and stalled.periods_to_restore == "6898"


def test_out_of_sample_path_and_finite_or_impossible_recovery() -> None:
    tape = generate(42, 50, 27)[1]
    period = Period.build(tape, 5)
    with pytest.raises(ValueError, match="Repeated obligation"):
        replay([period, period], [period.data.pairs[0]] * 2, ADAPTIVE, 100, [120, 120])
    result = compare_recovery(tape)
    summary = result["summary"]
    assert isinstance(summary, dict)
    assert all(s["min_balance"] >= 15 for s in summary.values())
    adverse = result["adverse"]
    assert isinstance(adverse, dict)
    for path in adverse.values():
        assert len(path["stages"]) == 3
        assert sum(row["inflow"] for row in path["recovery"]) == path["restoration_gap"]
        assert len(path["recovery"]) == path["periods_at_refill"]
        if path["restoration_gap"]:
            assert path["periods_at_zero"] is None
            assert path["recovery"][-1]["closing"] == path["restoration_target"]
