"""Causal method selection and real production under constrained expansion."""

import sys
from decimal import Decimal

import pytest
from pydantic import TypeAdapter, ValidationError

from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
)
from cooperative_clearing.modules.risk.domain.capacity_stability import (
    CapacityResult,
    StabilityPolicy,
)
from cooperative_clearing.modules.risk.domain.forecast_selection import (
    METHODS,
    ForecastChoice,
    LineReservation,
    Method,
    SelectionPolicy,
    SpareCapacity,
    choose_method,
    reserve_line,
)

EMPTY = SpareCapacity(0, Decimal(0))


def decide(
    gains: list[int], held: int = 3, previous: Method = "WINDOW", **options: object
) -> ForecastChoice:
    policy = SelectionPolicy(stability=StabilityPolicy.model_validate(options))
    history: list[dict[Method, Decimal]] = [
        {"WINDOW": Decimal(0), "REVISED": Decimal(x), "LAST": Decimal(-1)} for x in gains
    ]
    return choose_method(policy, previous, history, 10, {m: [] for m in METHODS}, EMPTY, held)


def test_guard_filters_one_off_gains_correlated_wins_and_churn() -> None:
    for data, held, reason in (
        ([10, 10], 3, "HISTORY"),
        ([0, 100, 0, 0], 3, "FRAGILE"),
        ([1, -3, 1, 100], 3, "FRAGILE"),
        ([0, 0, 8, 6], 3, "FRAGILE"),
        ([1, 1, 2, 0], 2, "HOLD"),
        ([0, 0, 0], 3, "LEADER"),
    ):
        result = decide(data, held)
        assert result.review and result.review.reason == reason
        assert not result.switched
    assert not decide([1, 0, 1, 0], min_wins=3).switched
    winner = decide([2, 0, 1, 0])
    assert winner.method == "REVISED" and winner.review
    assert winner.review.reason == "SWITCH" and winner.review.wins == 2
    assert winner.review.without_best == 1 and winner.review.hurdle == Decimal("0.4")
    fallback = decide([-1, 0, 0], 1, "REVISED")
    assert fallback.method == "WINDOW" and fallback.review and fallback.review.reason == "FALLBACK"
    frozen = decide([1, 1, 1], window_only=True)
    assert frozen.method == "WINDOW" and frozen.review and frozen.review.reason == "FIXED"


def quote(value: int, *, prior: int = 0, limits: tuple[int, ...] = (3, 3, 3)) -> LineReservation:
    return reserve_line(
        SelectionPolicy(stability=StabilityPolicy(prior_slots=prior)),
        predicted=1,
        errors=[0, 0, 2],
        capacity=3,
        price=10,
        booking_bps=5,
        rush_bps=100,
        spare=SpareCapacity(8, Decimal(8)),
        max_extra=2,
        month=4,
        start=1,
        history=[
            CapacityResult(
                flexible=3,
                available=3,
                own=1,
                requested=0,
                granted=0,
                denied=0,
                rerouted=0,
                unmet=0,
                quota=2,
                used=1,
                earned=Decimal(value),
            )
        ],
        flexible=list(limits),
        margin=4,
    )


def test_slot_value_uses_offered_quota_and_paired_demand_errors() -> None:
    low, busy = quote(0), quote(3)
    assert low.estimate and busy.estimate and busy.estimate.unit_value == Decimal("1.5")
    assert low.reserved == 3 and busy.reserved == 1
    pooled = quote(3, prior=2)
    assert pooled.estimate and pooled.estimate.unit_value == Decimal("1.25")
    negative = quote(-2)
    assert negative.estimate and negative.estimate.earned == -2
    assert negative.estimate.unit_value == 0
    # A lost slot matters when the surge and the loss coincide, not in a quiet month.
    assert quote(2, limits=(0, 3, 3)).reserved == 1
    constrained = quote(2, limits=(3, 3, 0))
    assert constrained.reserved == 3
    assert constrained.estimate and not constrained.estimate.denied_scenarios
    costly = quote(3, limits=(3, 3, 0))
    assert costly.reserved == 1 and costly.estimate
    assert costly.estimate.denied_scenarios == 1 and costly.estimate.expected_loss == 2


def experiment(**stable: object) -> JointExperiment:
    return JointExperiment.model_validate(
        {
            "seed": 11,
            "months": 24,
            "cash": 160,
            "income": 18,
            "raw_cut_bps": 3000,
            "demand": {
                "priority": {"forecast": {"revision": {"selection": {"stability": stable}}}},
                "shocks": [{"start": 9, "months": 8, "lots": 1}],
                "quiet_every": 4,
                "wait_months": 0,
                "recovery_months": 3,
            },
        }
    )


def test_outage_recalculates_only_from_its_date_and_never_trains_on_the_future() -> None:
    full = compare_joint(experiment())
    spec = experiment(outages=[dict(start=17, months=3, lines=6)])
    limited = compare_joint(spec)
    x, y = full.forecast_stress, limited.forecast_stress
    assert x and y and x.selection and y.selection and y.selection.stability
    assert x.selection.timeline[:17] == y.selection.timeline[:17]
    assert x.selection.timeline[17] != y.selection.timeline[17]
    assert full.trials[:-4] == limited.trials[:-4]
    assert full.trials[-1].timeline[:16] == limited.trials[-1].timeline[:16]
    assert y.issued.physical and y.issued.physical.denied == 12
    assert (
        y.issued.physical.unmet == 12 and y.issued.value < y.selection.stability.unrestricted.value
    )
    assert limited.recommended == "LOCAL" and limited.trials[-1].objections
    assert "BASELINE" in limited.trials[-1].objections
    assert y.exact.physical and not y.exact.physical.denied
    lines = (line for c in y.selection.timeline for line in c.lines)
    assert len({line.estimate.unit_value for line in lines if line.estimate}) > 1
    assert any(c.review and c.review.reason == "FRAGILE" for c in y.selection.timeline)
    for trial in limited.trials[-4:]:
        assert trial.demand and trial.demand.priority
        if trial.mode.startswith("RESERVED"):
            assert trial.demand.priority.totals.displaced == 0
        assert spec.routing
        stock = 12 * spec.routing.initial
        cash = 12 * (spec.cash + spec.wallet) - 4 * stock
        for row, choice in zip(trial.timeline, y.selection.timeline, strict=True):
            f, r, d, c = row.forecast, row.routing, row.demand, row.coordination
            assert r and c and d and f and f.lines and f.physical and f.costs
            p = f.physical
            assert p.requested == f.shortfall == p.granted + p.denied
            assert p.denied == p.rerouted + p.unmet
            assert f.reserved + p.granted == f.protected <= p.available - p.quota
            assert f.costs.rush == Decimal("0.10") * p.granted
            assert row.produced == p.own + p.used <= p.available
            assert stock + row.delivered == row.stock + c.owned + row.produced
            stock = row.stock + c.owned
            assert cash + row.income == (
                row.cash
                + row.wallet
                + row.rebuilt
                + row.premium
                + r.paid
                + r.freight
                + 4 * (row.produced - c.used + c.bought)
            )
            cash = row.cash + row.wallet
            assert sum(spec.orders(row.month)) + d.additional == (
                row.produced + row.buy_gap + row.finance_gap + row.material_gap + p.unmet
            )
            for a, b in zip(f.lines, choice.lines, strict=True):
                assert a.available == min(3, b.reserved + a.flexible)
                assert a.granted == min(a.requested, a.flexible)
                assert a.own + a.used <= a.available and a.used <= a.quota


def test_wait_discount_and_freight_are_charged_once_to_the_actual_maker() -> None:
    spec = experiment(outages=[dict(start=17, months=3, lines=6)])
    report = compare_joint(spec.model_copy(update={"seed": 42}))
    stress = report.forecast_stress
    assert stress and stress.selection
    opening = stress.selection.timeline[16]
    first, seventh = opening.lines[0].estimate, opening.lines[6].estimate
    assert first and seventh and first.slots == seventh.slots == 12
    assert first.used == 0 and seventh.used == 4
    assert first.unit_value == Decimal("0.036458") and seventh.unit_value == Decimal("0.786458")
    row = report.trials[-1].timeline[19]
    assert row.forecast and row.forecast.lines and row.forecast.physical
    assert row.routing and row.demand and row.demand.priority
    lines = row.forecast.lines
    assert lines[6].used == lines[7].used == 2
    assert (lines[6].earned, lines[7].earned) == (Decimal("3.75"), Decimal("1.50"))
    loss = row.demand.priority.wait_loss
    assert loss == Decimal("11.25")
    assert sum(line.earned for line in lines) == row.forecast.physical.earned
    assert row.forecast.physical.earned == 4 * row.forecast.used - row.routing.freight - loss


def test_neighbors_cover_physical_refusals_with_funded_slots() -> None:
    spec = experiment(outages=[dict(start=12, months=1, lines=4)]).model_dump()
    spec.update(raw_cut_bps=0, income=32, routing={"neighbors": 8})
    spec["demand"]["shocks"] = [
        dict(start=5, months=7, lots=1),
        dict(start=12, months=1, lots=3, lines=4),
    ]
    report = compare_joint(JointExperiment.model_validate(spec))
    row = report.trials[-1].timeline[11]
    assert row.forecast and row.forecast.physical and row.forecast.lines
    a = row.forecast.physical
    assert a.denied == a.rerouted == 8 and a.unmet == 0
    assert a.used >= 8 and row.forecast.current >= 8
    assert row.routing and a.earned == 4 * a.used - row.routing.freight
    assert sum(line.used for line in row.forecast.lines[4:]) == a.used


def test_window_lock_and_zero_expansion_do_not_mint_a_spare_quota() -> None:
    report = compare_joint(experiment(window_only=True, rush_limit=0))
    s = report.forecast_stress
    assert s and s.selection and s.selection.stability and not s.selection.switches
    assert s.issued == s.selection.methods[0].result
    assert s.issued.physical and s.issued.physical.denied > 0
    assert not s.issued.physical.granted and not s.issued.physical.quota
    assert not s.issued.costs.rush and not s.issued.physical.used
    spec = report.experiment.model_dump()
    del spec["demand"]["priority"]["forecast"]["revision"]["selection"]["stability"]
    old = compare_joint(JointExperiment.model_validate(spec))
    data = TypeAdapter(JointReport).dump_python(old, mode="json")
    selection = data["forecast_stress"]["selection"]
    assert "stability" not in selection and "review" not in selection["timeline"][0]
    assert "physical" not in data["forecast_stress"]["issued"]


@pytest.mark.parametrize(
    "options",
    [
        {"min_wins": 9},
        {"hold_months": True},
        {"rush_limit": -1},
        {"window_only": 1},
        {"prior_slots": 73},
        {"future": 1},
        {"outages": []},
        {"outages": [dict(start=24, months=2)]},
        {"outages": [dict(start=2, months=1, first_line=11, lines=3)]},
        {"rush_limit": 0, "outages": [dict(start=3, months=1, available=1)]},
        {"outages": [dict(start=1, months=2), dict(start=2, months=1)]},
    ],
)
def test_invalid_capacity_calendar(options: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        experiment(**options)


def test_independent_lines_can_overlap_and_cli_keeps_zeroes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cooperative_clearing import cli
    from cooperative_clearing.modules.clearing.stress import simulation

    captured: dict[str, object] = {}

    def collect(**options: object) -> dict[str, object]:
        captured.update(options)
        return {}

    monkeypatch.setattr(simulation, "run_stress", collect)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coopctl",
            "stress-clearing",
            "--forecast-hold-months",
            "0",
            "--window-only",
            "--forecast-prior-slots",
            "0",
            "--rush-limit",
            "1",
            "--capacity-outage",
            "7",
            "2",
            "1",
            "3",
            "0",
            "--capacity-outage",
            "7",
            "1",
            "4",
            "1",
            "0",
        ],
    )
    cli.main()
    stable = dict(
        hold_months=0,
        prior_slots=0,
        window_only=True,
        rush_limit=1,
        outages=[
            dict(start=7, months=2, first_line=1, lines=3, available=0),
            dict(start=7, months=1, first_line=4, lines=1, available=0),
        ],
    )
    assert captured["demand_options"] == {
        "priority": {"forecast": {"revision": {"selection": {"stability": stable}}}}
    }
    assert StabilityPolicy.model_validate(stable).observed(7, 5) == [0, 0, 0, 0, 1]
