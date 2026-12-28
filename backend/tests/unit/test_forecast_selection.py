"""Out-of-sample selection, economic reservation and matched shadow plans."""

import sys
from decimal import Decimal
from itertools import product

import pytest
from pydantic import TypeAdapter, ValidationError

from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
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


def quote(
    errors: list[int],
    *,
    fee: int = 5,
    rush: int = 100,
    spare: SpareCapacity = EMPTY,
    extra: int = 2,
    service: int = 5000,
    coverage: int = 8000,
    month: int = 10,
) -> LineReservation:
    return reserve_line(
        SelectionPolicy(coverage_bps=coverage, service_bps=service),
        predicted=1,
        errors=errors,
        capacity=3,
        price=10,
        booking_bps=fee,
        rush_bps=rush,
        spare=spare,
        max_extra=extra,
        month=month,
        start=2,
    )


def test_signed_scenarios_age_out_clip_and_shrink_with_evidence() -> None:
    assert quote([], month=1).reserved == 0
    assert quote([], month=2, fee=1000, rush=0, service=0).reserved == 3
    sparse = quote([])
    assert sparse.weights == [1, 2, 1, 1] and (sparse.lower, sparse.upper) == (0, 3)
    stable = quote([3, -2] + [0] * 8)
    assert stable.samples == 8 and stable.lower == stable.upper == stable.reserved == 1
    varying = quote([-3, 0, 3])
    assert varying.weights == [1, 2, 0, 1]
    assert (varying.lower, varying.upper) == (0, 3)
    narrow = quote([-3, 0, 3], coverage=5000)
    assert narrow.lower == narrow.upper == 1
    assert narrow.reserved == varying.reserved == 3
    assert varying.expected_cost == Decimal("0.015")


def test_spare_value_and_service_floor_can_reverse_the_price_only_decision() -> None:
    productive = SpareCapacity(2, Decimal("1.5"))
    errors = [-1, 0, 2]
    assert quote(errors, spare=productive).reserved == 1
    assert quote(errors, spare=productive, extra=0).reserved == 3
    protected = quote(errors, spare=productive, service=10000)
    assert protected.reserved == 3
    assert protected.blocked_value == Decimal("1.125")
    assert protected.expected_cost == Decimal("0.015")
    assert quote(errors, fee=200, service=0).reserved == 0
    assert quote(errors, fee=0, rush=0).reserved == 1


def test_every_reservation_minimizes_loss_under_the_integer_coverage_constraint() -> None:
    for fee, rush, service, extra, errors in product(
        (0, 5, 10000),
        (0, 100, 10000),
        (0, 1, 5000, 9999, 10000),
        range(4),
        ([], [-1, -1, 2], [1, 1, 0, -3]),
    ):
        spare = SpareCapacity(7, Decimal("1.4201"))
        q = quote(errors, fee=fee, rush=rush, service=service, extra=extra, spare=spare)
        options = []
        for r in range(4):
            if 10000 * sum(q.weights[: r + 1]) < service * sum(q.weights):
                continue
            loss = Decimal(0)
            for actual, count in enumerate(q.weights):
                slots = min(extra, 3 - actual)
                unavailable = max(0, slots - (3 - r))
                charge = Decimal(fee * r + rush * max(0, actual - r)) / 1000
                loss += count * (charge * spare.slots + spare.value * unavailable)
            options.append((loss, r))
        assert q.reserved == min(options)[1]


def test_only_material_closed_gains_switch_methods_and_expired_scores_drop_out() -> None:
    policy = SelectionPolicy(lookback=2, min_history=2, switch_bps=100)
    offers: dict[Method, list[LineReservation]] = {m: [] for m in METHODS}

    def pick(*gains: str) -> ForecastChoice:
        rows: list[dict[Method, Decimal]] = [
            {"WINDOW": Decimal(0), "REVISED": Decimal(g), "LAST": Decimal(-1)} for g in gains
        ]
        return choose_method(policy, "WINDOW", rows, 10, offers, EMPTY)

    assert not pick("100").switched
    assert not pick("100", "0.1", "0.1").switched
    chosen = pick("-100", "0.1", "0.1001")
    assert chosen.switched and chosen.method == "REVISED" and chosen.months == 2


def experiment(
    *, shock: bool = True, starts: list[int] | None = None, **selection: int
) -> JointExperiment:
    return JointExperiment.model_validate(
        {
            "months": 24,
            "seed": 42,
            "cash": 160,
            "income": 18,
            "raw_cut_bps": 7000,
            "demand": {
                "priority": {
                    "first_months": starts,
                    "forecast": {"revision": {"selection": selection}},
                },
                "shocks": [{"start": 9, "months": 8, "lots": 1}] if shock else None,
                "quiet_every": 4,
                "wait_months": 0,
                "recovery_months": 3,
            },
        }
    )


def test_opening_choices_and_scores_cannot_see_future_demand() -> None:
    a = compare_joint(experiment(switch_bps=5))
    b = compare_joint(experiment(shock=False, switch_bps=5))
    assert a.forecast_stress and b.forecast_stress
    x, y = a.forecast_stress.selection, b.forecast_stress.selection
    assert x and y
    assert x.timeline[:9] == y.timeline[:9] and x.timeline[9] != y.timeline[9]
    assert a.trials[-1].timeline[:8] == b.trials[-1].timeline[:8]
    assert x.switches > 0 and not y.switches
    assert {c.method for c in x.timeline} == set(METHODS)
    assert x.switches == sum(c.switched for c in x.timeline)
    assert all(c.method == "WINDOW" for c in x.timeline[:3])
    assert all(c.months == min(k, 8) for k, c in enumerate(x.timeline))
    assert all(c.spare.slots == 0 for c in x.timeline[:4])


def test_independent_queues_and_held_out_coverage_reconcile_with_both_controls() -> None:
    starts = [1] * 9 + [5, 12, 25]
    spec = experiment(starts=starts, lookback=24, service_bps=8000)
    report = compare_joint(spec)
    stress = report.forecast_stress
    assert stress and stress.selection
    s = stress.selection
    assert s.evaluated == sum(25 - m for m in starts)
    assert [x.value for x in s.next_month.scores] == [m.result.value for m in s.methods]
    assert s.next_month.lines[-1].reserved == 3
    covered = width = sufficient = 0
    for month, c in enumerate(s.timeline, 1):
        for i, actual in enumerate(spec.orders(month)):
            line = c.lines[i]
            if month < starts[i]:
                assert line.predicted == line.reserved == line.samples == 0
                continue
            assert line.samples == month - starts[i]
            assert 0 <= line.lower <= line.upper <= 3
            assert sum(line.weights[: line.reserved + 1]) * 5 >= sum(line.weights) * 4
            covered += int(line.lower <= actual <= line.upper)
            sufficient += int(actual <= line.reserved)
            width += line.upper - line.lower
    assert (covered, sufficient, width) == (s.covered, s.sufficient, s.width)
    for trial in report.trials[-4:]:
        assert trial.forecast and trial.forecast.costs and trial.demand and trial.demand.priority
        assert trial.forecast.outlook[0] == sum(line.predicted for line in s.next_month.lines)
        assert not trial.demand.priority.totals.displaced
        assert not trial.demand.priority.totals.local_shortfall
        assert trial.audit and not trial.audit.breaches
        assert trial.demand.priority.value == (
            4 * trial.produced
            - trial.audit.freight
            - trial.audit.storage
            - trial.demand.priority.totals.wait_loss
            - trial.forecast.costs.total
        )
        for k, row in enumerate(trial.timeline):
            f = row.forecast
            assert f and f.used <= min(f.quota, f.free_stock)
            assert f.reserved == sum(line.reserved for line in s.timeline[k].lines)
            assert f.predicted == sum(line.predicted for line in s.timeline[k].lines)
            if k:
                last = trial.timeline[k - 1].forecast
                assert last and last.outlook[0] == f.predicted
    plan, actual_path = report.trials[-3::2]
    assert actual_path.demand
    assert actual_path.produced - plan.produced == actual_path.demand.totals.additional


def test_manual_benchmarks_are_unchanged_and_inactive_lines_are_not_scored() -> None:
    spec = experiment()
    assert spec.demand and spec.demand.priority
    priority = spec.demand.priority
    assert priority.forecast and priority.forecast.revision
    params = spec.model_dump()
    del params["demand"]["priority"]["forecast"]["revision"]["selection"]
    baseline = compare_joint(JointExperiment.model_validate(params))
    old, current = baseline.forecast_stress, compare_joint(spec).forecast_stress
    assert old and current and current.selection
    assert old.issued == current.selection.manual
    assert old.static == current.static and old.exact == current.exact
    data = TypeAdapter(JointReport).dump_python(baseline, mode="json")
    assert "selection" not in data["forecast_stress"]
    inactive = compare_joint(experiment(starts=[25] * 12)).forecast_stress
    assert inactive and inactive.selection
    assert inactive.selection.evaluated == inactive.selection.next_month.months == 0
    assert inactive.issued.costs.total == 0


@pytest.mark.parametrize(
    "options",
    [
        {"lookback": 0},
        {"lookback": 25},
        {"lookback": 3, "min_history": 4},
        {"min_history": False},
        {"service_bps": -1},
        {"coverage_bps": 0},
        {"coverage_bps": "9000"},
        {"switch_bps": 10001},
        {"future": 1},
    ],
)
def test_invalid_selection(options: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SelectionPolicy.model_validate(options)


def test_cli_activates_selection_and_keeps_zeroes(monkeypatch: pytest.MonkeyPatch) -> None:
    from cooperative_clearing import cli
    from cooperative_clearing.modules.clearing.stress import simulation

    captured: dict[str, object] = {}

    def collect(**options: object) -> dict[str, object]:
        captured.update(options)
        return {}

    monkeypatch.setattr(simulation, "run_stress", collect)
    args = ["coopctl", "stress-clearing", "--auto-forecast"]
    monkeypatch.setattr(sys, "argv", args)
    cli.main()
    assert captured["demand_options"] == {"priority": {"forecast": {"revision": {"selection": {}}}}}
    monkeypatch.setattr(
        sys, "argv", [*args, "--forecast-service-bps", "0", "--forecast-lookback", "7"]
    )
    cli.main()
    assert captured["demand_options"] == {
        "priority": {"forecast": {"revision": {"selection": {"lookback": 7, "service_bps": 0}}}}
    }
