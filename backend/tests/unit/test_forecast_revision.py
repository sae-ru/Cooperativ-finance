"""Causal regime changes, explicit capacity charges and same-tape controls."""

import sys
from decimal import Decimal

import pytest
from pydantic import TypeAdapter, ValidationError

from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
)
from cooperative_clearing.modules.risk.domain.demand_forecast import (
    DemandForecaster,
    ForecastPolicy,
    ForecastRevision,
    sum_costs,
)


def experiment(**revision: int) -> JointExperiment:
    return JointExperiment.model_validate(
        {
            "seed": 38,
            "months": 24,
            "cash": 160,
            "income": 18,
            "raw_cut_bps": 3000,
            "demand": {
                "shocks": [{"start": 9, "months": 8, "lots": 1}],
                "quiet_every": 4,
                "wait_months": 0,
                "recovery_months": 3,
                "priority": {"forecast": {"revision": revision}},
            },
        }
    )


def test_learn_changes_per_line_only_after_confirmation() -> None:
    f = DemandForecaster(ForecastPolicy(season=0, revision=ForecastRevision()), [1, 5], 3)
    for _ in range(4):
        assert not any(f.record([3, 0]))
    assert f.reserve() == [3, 3]
    assert f.record([0, 3]) == [False, False]
    assert f.reserve() == [3, 3]
    assert f.record([0, 3]) == [True, False]
    assert f.outlook() == [[0, 3]] * 3
    assert f.record([3, 3]) == [False, False]
    assert f.record([3, 3]) == [True, False]
    assert f.reserve() == [3, 3]
    assert not any(f.record([0, 3]))
    assert not any(f.record([3, 3]))  # a pulse cannot reset history
    assert f.outlook()[0][0] > 0


def test_unknown_shocks_cannot_change_the_opening_or_any_earlier_decision() -> None:
    spec = experiment()
    assert spec.demand
    no_shock = spec.model_copy(update={"demand": spec.demand.model_copy(update={"shocks": None})})
    assert no_shock.scheduled_orders(9) == spec.scheduled_orders(9) == [3] * 12
    a, b = compare_joint(spec), compare_joint(no_shock)
    for x, y in zip(a.trials, b.trials, strict=True):
        assert x.timeline[:8] == y.timeline[:8]
        if x.forecast:
            before, after = x.timeline[8].forecast, y.timeline[8].forecast
            assert before and after
            assert (before.predicted, before.reserved) == (after.predicted, after.reserved)
    assert a.forecast_stress and len(a.trials) == 18
    assert a.forecast_stress.exact.error == 0 < a.forecast_stress.issued.error


def test_costs_and_idle_subset_are_charged_once_and_can_veto_a_plan() -> None:
    free = compare_joint(experiment(booking_bps=0, rush_bps=0))
    costly = compare_joint(experiment(booking_bps=5000, rush_bps=10000))
    assert costly.recommended == "LOCAL"
    assert free.forecast_stress and costly.forecast_stress
    for a, b in zip(free.trials[-4:], costly.trials[-4:], strict=True):
        assert a.demand and b.demand and a.demand.priority and b.demand.priority
        assert a.forecast and b.forecast and b.forecast.costs and b.forecast.line_costs
        cost = b.forecast.costs
        assert cost.total == 5 * b.forecast.reserved + 10 * b.forecast.shortfall
        assert 0 < cost.unused == cost.idle * 5 <= cost.booking
        assert cost.total == cost.booking + cost.rush
        assert cost == sum_costs(b.forecast.line_costs)
        assert cost.over + cost.under == b.forecast.error
        assert b.forecast.reserved + b.forecast.shortfall == b.demand.totals.arrivals + cost.idle
        assert a.demand.net_margin - b.demand.net_margin == cost.total
        assert a.demand.priority.value - b.demand.priority.value == cost.total
        assert b.objections and "CAPACITY_COST" in b.objections
        for x, y in zip(a.timeline, b.timeline, strict=True):
            assert (x.wallet, x.cash) == (y.wallet, y.cash)
            assert (x.stock, x.produced) == (y.stock, y.produced)
        assert not b.demand.priority.totals.displaced
        assert not b.demand.priority.totals.local_shortfall


def test_reduced_forecast_error_can_cost_more_when_demand_returns() -> None:
    report = compare_joint(
        JointExperiment.model_validate(
            {
                "months": 12,
                "demand": {
                    "shocks": [{"start": 5, "months": 4, "lots": 0}],
                    "priority": {"forecast": {"revision": {}}},
                },
            }
        )
    )
    r = report.forecast_stress
    assert r and r.issued.error < r.static.error
    assert r.issued.costs.idle < r.static.costs.idle
    assert r.issued.costs.rush > r.static.costs.rush
    assert r.issued.costs.total == Decimal("6.36") > r.static.costs.total == Decimal("3.30")
    assert r.exact.error == r.exact.shortfall == r.exact.costs.blocked == 0
    assert r.exact.costs.total == Decimal("1.44")


def test_fixed_control_and_legacy_contract() -> None:
    plan = experiment(confirm=0, bias=-1)
    stress = compare_joint(plan).forecast_stress
    assert stress and stress.static == stress.issued
    adaptive = compare_joint(experiment(bias=-1)).forecast_stress
    assert adaptive and adaptive.static == stress.issued
    assert adaptive.exact == stress.exact
    assert not stress.issued.costs.changes and stress.issued.costs.under > 0
    old = JointExperiment.model_validate({"months": 12, "demand": {"priority": {"forecast": {}}}})
    data = TypeAdapter(JointReport).dump_python(compare_joint(old), mode="json")
    assert "forecast_stress" not in data and "shocks" not in data["experiment"]["demand"]
    assert "revision" not in data["experiment"]["demand"]["priority"]["forecast"]
    assert "costs" not in data["trials"][-1]["forecast"]


@pytest.mark.parametrize(
    "params",
    [
        {"trigger": 0},
        {"trigger": 4},
        {"confirm": True},
        {"confirm": 7},
        {"bias": -4},
        {"booking_bps": -1},
        {"rush_bps": 10001},
        {"bias": "1"},
        {"leak": 1},
    ],
)
def test_invalid_revision(params: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ForecastRevision.model_validate(params)


@pytest.mark.parametrize(
    "overrides",
    [
        {"start": 0},
        {"months": 0},
        {"start": 11},
        {"lots": 4},
        {"lines": 13},
        {"lots": True},
    ],
)
def test_invalid_calendar(overrides: dict[str, object]) -> None:
    shock = {"start": 6, "months": 3, "lots": 0}
    for shocks in ([{**shock, **overrides}], [shock, shock]):
        with pytest.raises(ValidationError):
            JointExperiment.model_validate({"months": 12, "demand": {"shocks": shocks}})


def test_cli_forwards_multiple_surprises_and_zero_values(monkeypatch: pytest.MonkeyPatch) -> None:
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
            "--adapt-forecast",
            "--forecast-trigger",
            "2",
            "--forecast-confirm",
            "0",
            "--booking-bps",
            "0",
            "--rush-bps",
            "50",
            "--forecast-bias",
            "-1",
            "--demand-shock",
            "4",
            "2",
            "1",
            "5",
            "--demand-shock",
            "6",
            "2",
            "3",
            "12",
        ],
    )
    cli.main()
    assert captured["demand_options"] == {
        "shocks": [
            {"start": 4, "months": 2, "lots": 1, "lines": 5},
            {"start": 6, "months": 2, "lots": 3, "lines": 12},
        ],
        "priority": {
            "forecast": {
                "revision": {
                    "trigger": 2,
                    "confirm": 0,
                    "bias": -1,
                    "booking_bps": 0,
                    "rush_bps": 50,
                }
            }
        },
    }
