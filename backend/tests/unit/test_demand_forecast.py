"""Protection of the funded schedule and causal demand forecasts."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint


def experiment(**forecast: int) -> JointExperiment:
    return JointExperiment.model_validate(
        {
            "seed": 42,
            "months": 60,
            "demand": {
                "wait_months": 0,
                "quiet_every": 4,
                "recovery_months": 3,
                "priority": {"forecast": forecast},
            },
        }
    )


def test_reservations_learn_seasons_and_hold_announced_first_orders() -> None:
    from cooperative_clearing.modules.risk.domain.demand_forecast import (
        DemandForecaster,
        ForecastPolicy,
    )

    p = ForecastPolicy(window=4, season=2, horizon=3, buffer_bps=5000)
    f = DemandForecaster(p, [1, 4], 3)
    assert f.outlook() == [[3, 0], [3, 0], [3, 0]]
    f.record([3, 0])
    assert f.outlook()[2] == [3, 3]
    f.record([1, 0])
    f.record([3, 0])
    assert f.outlook()[0] == [1, 3]
    assert f.reserve() == [1, 3]
    f.record([3, 3])
    f.record([3, 3])
    assert f.outlook()[0] == [2, 3]
    assert f.reserve() == [3, 3]


def test_no_future_wallet_or_material_is_borrowed() -> None:
    from cooperative_clearing.modules.risk.domain.demand_forecast import free_stock, free_wallet

    assert free_stock(26, 10, 36) == 0
    assert free_stock(29, 10, 36) == 3
    assert free_stock(36, 0, 36) == 0
    assert (
        free_wallet(
            65, paid=10, closing_wage=6, months=2, price=10, capacity=3, income=12, floor=10
        )
        == 9
    )
    assert (
        free_wallet(65, paid=10, closing_wage=6, months=2, price=10, capacity=3, income=60, floor=0)
        == 49
    )


@pytest.mark.parametrize(
    "invalid",
    [
        {"horizon": 0},
        {"window": 25},
        {"season": 13},
        {"max_extra": 4},
        {"buffer_bps": -1},
        {"window": True},
        {"unknown": 1},
    ],
)
def test_invalid_forecast(invalid: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        experiment(**invalid)


@pytest.mark.parametrize("seed", [42, 301])
def test_returns_protect_every_delivery_and_settle_real_costs(seed: int) -> None:
    report = compare_joint(experiment().model_copy(update={"seed": seed}))
    assert len(report.trials) == 18
    paths = {str(p.mode): p for p in report.trials}
    for suffix in ("", "_CONTROL"):
        local = paths["LOCAL" + suffix]
        plan = paths["FORECAST" + suffix]
        actual = paths["RESERVED" + suffix]
        assert actual.produced >= plan.produced > local.produced
        assert actual.demand and actual.demand.priority and actual.forecast
        assert actual.demand.priority.reference == plan.mode
        score = actual.demand.priority.totals
        assert (
            score.displaced
            == score.first_displaced
            == score.urgent_displaced
            == score.local_shortfall
            == 0
        )
        assert actual.demand.totals.recovered == actual.produced - plan.produced
        assert bool(actual.demand.totals.recovered) == (seed == 301)
        assert actual.forecast.used == actual.demand.totals.additional + actual.forecast.current
        assert plan.forecast and actual.forecast.current == plan.forecast.current
        assert actual.forecast.capacity == 36 * 60
        assert len(actual.forecast.buyers) == 12
        assert sum(b.used for b in actual.forecast.buyers) == actual.forecast.used
        assert actual.forecast.used <= actual.forecast.quota
        assert actual.audit and not actual.audit.breaches and not actual.objections
        assert actual.premium == local.premium and actual.uncovered == local.uncovered
        prior = 0
        for base, row in zip(local.timeline, actual.timeline, strict=True):
            f = row.forecast
            assert f and row.demand and row.demand.priority
            assert f.used == row.demand.additional + f.current == row.produced - base.produced
            assert f.used <= min(f.quota, f.free_stock)
            assert f.quota + f.protected <= 36 and row.produced <= 36
            assert row.stock == base.stock - f.used
            assert row.delivered == base.delivered + prior <= 36
            assert row.demand.priority.displaced == 0
            assert row.cash == base.cash + f.maker_surplus
            assert row.wallet == base.wallet - f.spent + f.wages
            assert row.demand.priority.local_shortfall == 0
            prior = f.used
        assert (
            actual.demand.priority.value
            == Decimal(4 * actual.produced - actual.audit.freight - actual.audit.storage)
            - score.wait_loss
        )
    assert report.recommended == ("RESERVED" if seed == 301 else "FORECAST")


def test_closed_quota_has_no_side_effects_or_fake_orders() -> None:
    report = compare_joint(experiment(max_extra=0))
    plan, actual = report.trials[-3::2]
    assert actual.forecast and actual.forecast.used == actual.forecast.quota == 0
    assert actual.produced == plan.produced
    assert actual.demand and plan.demand
    assert actual.demand.totals == plan.demand.totals
    assert actual.audit == plan.audit


def test_new_orders_cannot_be_displaced_by_returns_or_later_shocks() -> None:
    from cooperative_clearing.modules.clearing.stress.insurance import Shock, _tape
    from cooperative_clearing.modules.clearing.stress.joint import replay

    spec = JointExperiment.model_validate(
        {
            "months": 24,
            "seed": 304,
            "demand": {
                "quiet_every": 4,
                "buyer_waits": [0, 1, 2] * 4,
                "recovery_months": 3,
                "priority": {
                    "first_months": [1] * 9 + [3, 5, 9],
                    "urgent_by_buyer": [0, 1, 2] * 4,
                    "forecast": {},
                },
            },
        }
    )
    tape = _tape(spec)
    original = replay(spec, tape)
    last = original.trials[-1]
    assert last.demand and last.demand.priority
    assert all(not b.displaced and not b.local_shortfall for b in last.demand.priority.buyers)
    tape[15] = [Shock(i, 150, 0, True) for i in range(5)]
    changed = replay(spec, tape).trials[-1]
    assert changed.timeline[:15] == last.timeline[:15]
    assert changed.timeline[15].forecast == last.timeline[15].forecast


def test_forecast_cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import json
    import sys

    from cooperative_clearing.cli import main

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coopctl",
            "stress-clearing",
            "--forecast-demand",
            "--forecast-window",
            "7",
            "--forecast-season",
            "0",
            "--forecast-horizon",
            "4",
            "--forecast-buffer-bps",
            "3000",
            "--max-extra-lots",
            "1",
            "--insurance-months",
            "12",
        ],
    )
    main()
    report = json.loads(capsys.readouterr().out)["joint_crisis"]
    assert report["experiment"]["demand"]["priority"]["forecast"] == {
        "window": 7,
        "season": 0,
        "horizon": 4,
        "buffer_bps": 3000,
        "max_extra": 1,
    }
    assert report["trials"][-1]["mode"] == "RESERVED"


def test_closed_production_quota_cannot_be_bypassed_by_a_legacy_strategy() -> None:
    spec = experiment(max_extra=0).model_copy(
        update={"cash": 160, "income": 18, "raw_cut_bps": 3000, "seed": 43}
    )
    report = compare_joint(spec)
    assert report.recommended == "LOCAL"
    assert report.trials[-1].produced == report.trials[1].produced
