"""Production plans must fund both the original orders and every replacement."""

from datetime import date, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.demand import Search, Switch, optimize
from cooperative_clearing.modules.risk.domain.production import ProductionPlan
from cooperative_clearing.shared.domain.errors import DomainError

DAY = date(2031, 1, 1)
END = DAY + timedelta(days=83)


def scenario() -> dict[str, Any]:
    source = {"machine": "oven", "day": 1, "minutes": "1", "parts": {"flour": "1"}}
    target = {"machine": "oven", "day": 1, "minutes": "2", "parts": {"flour": "2"}}
    return {
        "start": DAY,
        "materials": [{"code": "flour", "unit": "KG", "stock": "9", "booked": "1", "price": "1"}],
        "machines": [{"code": "oven", "day": 1, "minutes": 10, "booked": 2, "rate": "0"}],
        "jobs": {
            key: {"original": source.copy(), "alternative": target.copy()} for key in ["1", "2"]
        },
    }


def run(
    data: dict[str, Any],
    *,
    future: list[Payment] | None = None,
    funds: str = "0",
    budget: str = "0",
    demand: int = 30,
    partial: bool = True,
) -> Search:
    orders = [
        Switch(
            Payment(k, "buyer", "s", DAY + timedelta(days=2), D(v), False), "maker", D(2), ("line",)
        )
        for k, v in (("1", 10), ("2", 8))
    ]
    rows = [Payment("old", "maker", "buyer", DAY - timedelta(days=3), D(demand), True, partial)]
    return optimize(
        rows + (future or []),
        orders,
        {"line": D(4)},
        {"buyer": D(18), "maker": D(funds), "s": D(budget)},
        DAY,
        END,
        max_loss_bps=10000,
        production=ProductionPlan.model_validate(data),
        scale=2,
    )


def test_whole_basket_shares_stock_and_shift_with_original_orders() -> None:
    data = scenario()
    result = run(data)
    assert result.best.chosen == ["1", "2"]
    prod = result.best.production
    assert prod and prod.total_cost == 8 and prod.margin == 10 and prod.outlay == 0
    assert prod.batches[0].unit_cost == 2
    assert [r.used for r in prod.resources] == [8, 8]
    assert [p.arrears for p in prod.periods] == [12, 12, 12]
    assert not any(p.shifted or p.delayed_payments for p in prod.periods)
    data["materials"][0]["booked"] = "3"
    limited = run(data)
    assert limited.best.chosen == ["1"] and limited.blocked == {"material": 1}
    assert limited.best.production
    assert limited.best.production.resources[0].used == 6
    data["materials"][0]["booked"] = "1"
    data["machines"][0]["booked"] = 4
    machines = run(data)
    assert machines.best.chosen == ["1"] and machines.blocked == {"equipment": 1}
    data["machines"].append({**data["machines"][0], "day": 2})
    data["jobs"]["2"]["alternative"]["day"] = 2
    assert run(data).best.chosen == ["1", "2"]


def test_setup_and_variable_costs_are_funded_once_and_round_conservatively() -> None:
    data = scenario()
    data["machines"][0].update(minutes=30, rate="0.01")
    data["jobs"]["1"]["alternative"].update(setup=2, minutes="1.1", extra="0.101", fixed="1")
    short = run(data, funds="1.25", budget="0.04")
    assert short.blocked["working_capital"] == 2
    # Prepayment cannot divert a partial payment that was possible on day one.
    guarded = run(data, funds="1.30", budget="0.04")
    assert guarded.best == guarded.baseline and guarded.unsafe == 3
    result = run(data, funds="1.30", budget="0.04", demand=18, partial=False)
    assert result.best.production and result.best.chosen == ["1", "2"]
    job = result.best.production.batches[0]
    assert job.minutes == 5 and job.outlay == D("1.26") and job.cost == D("5.26")
    assert result.best.production.total_cost == D("9.30")
    assert result.best.production.margin == D("8.70")
    assert result.best.arrears == D(0)
    assert result.baseline.arrears == D(18)
    assert result.best.production.periods[-1].funds == D("18.04")
    data["jobs"]["1"]["alternative"]["fixed"] = "7"
    result = run(data, funds="1", budget="1", demand=8, partial=False)
    assert result.blocked["below_cost"] == 2 and result.best.chosen == ["2"]


def test_future_supplier_default_vetoes_a_short_term_gain_even_after_catch_up() -> None:
    rows = [
        Payment("later", "s", "warehouse", DAY + timedelta(days=36), D(12), False),
        Payment("return", "buyer", "s", DAY + timedelta(days=62), D(12), False),
    ]
    result = run(scenario(), future=rows)
    assert result.first_window and result.first_window.production
    assert result.first_window.chosen == ["1", "2"]
    projected = result.first_window.production.periods
    assert projected[0].shifted == 0 and projected[1].shifted == 12
    assert projected[2].shifted == 0 and projected[2].delayed_payments == 1
    assert result.best == result.baseline
    assert result.blocked["later_risk"] == 3


def test_invalid_inputs_and_infeasible_baseline_fail_closed() -> None:
    data = scenario()
    data["machines"].append(data["machines"][0].copy())
    with pytest.raises(DomainError):
        run(data)
    data = scenario()
    data["materials"][0]["stock"] = "4"
    with pytest.raises(DomainError, match="PRODUCTION_BASELINE"):
        run(data)
    data = scenario()
    data["jobs"]["1"]["alternative"]["day"] = 4
    data["machines"].append({**data["machines"][0], "day": 4})
    assert run(data).blocked["deadline"] == 2
    data["jobs"]["1"]["original"]["parts"] = {"fake": "1"}
    with pytest.raises(DomainError):
        run(data)
    data = scenario()
    data["jobs"]["1"]["original"]["minutes"] = "-1"
    with pytest.raises(ValidationError):
        run(data)


def test_production_stress_compares_same_ledger_through_three_windows() -> None:
    from cooperative_clearing.modules.clearing.stress.market import generate
    from cooperative_clearing.modules.clearing.stress.production import compare_production

    report = compare_production(generate(42, 50, 32)[1])
    assert report["model"] == "production-v1"
    assert len(report["cases"]) >= 16
    for case in report["cases"]:
        base, short, best = (case["paths"][k] for k in ("baseline", "first_window", "protected"))
        assert len(base["periods"]) == 3
        for i in range(3):
            a, b = base["periods"][i], best["periods"][i]
            assert b["arrears"] <= a["arrears"] and not b["shifted"] and not b["delayed_payments"]
            assert a["funds"] + base["outlay"] == b["funds"] + best["outlay"] == case["cash"]
        assert short["periods"][0]["arrears"] <= base["periods"][0]["arrears"]
    assert report["blocked"]["equipment"] and report["blocked"]["material"]


def test_temporary_repayment_acceleration_is_not_a_new_default() -> None:
    later = [Payment("refill", "other", "maker", DAY + timedelta(days=39), D(30), False)]
    orders = [
        Switch(Payment(k, "buyer", "s", DAY, D(10), False), "maker", D(2), ("line",))
        for k in ["1", "2"]
    ]
    result = optimize(
        [Payment("old", "maker", "buyer", DAY - timedelta(days=1), D(30), True), *later],
        orders,
        {"line": D(4)},
        {"buyer": D(20), "other": D(30)},
        DAY,
        END,
        max_loss_bps=10000,
        production=ProductionPlan.model_validate(scenario()),
    )
    assert result.best == result.baseline and result.first_window and result.first_window.chosen
    assert result.blocked == {"no_long_gain": 3}
    assert result.first_window.delayed_payments == 0 and result.first_window.repaid == 0


def test_verified_material_requires_current_lot_scale_and_validity_through_production() -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from cooperative_clearing.modules.risk.application.production import MaterialLot, check_inputs
    from cooperative_clearing.modules.risk.domain.production import Order, prepare

    now = datetime.combine(DAY, datetime.min.time(), UTC)
    ident = uuid4()
    data = scenario()
    raw = data["materials"][0]
    raw["lot_id"] = ident
    route = Switch(Payment("1", "buyer", "s", DAY, D(10), False), "maker", D(2), ("line",))

    def validate(stock: int, unit: str, days: int) -> None:
        lot = MaterialLot(ident, "number", "grain", unit, 2, D(stock), now + timedelta(days=days))
        check_inputs(ProductionPlan.model_validate(data), [lot], [route], now)

    validate(9, "KG", 1)
    for amount, unit, days in [(8, "KG", 2), (9, "L", 1), (9, "KG", 0)]:
        with pytest.raises(DomainError, match="PRODUCTION_STALE"):
            validate(amount, unit, days)
    data["jobs"]["1"]["alternative"]["parts"]["flour"] = "0.001"
    with pytest.raises(DomainError, match="UNIT_SCALE"):
        validate(9, "KG", 1)
    data["materials"].append({**raw, "code": "second"})
    orders = [Order(k, "s", "maker", D(2), D(10), (DAY, DAY)) for k in ["1", "2"]]
    with pytest.raises(DomainError, match="PRODUCTION_INVALID"):
        prepare(ProductionPlan.model_validate(data), orders, DAY, 2)


def test_production_plan_supports_all_24_inputs_and_global_cost_tiebreak() -> None:
    data = scenario()
    codes = ["Сырьё_" + str(i) for i in range(24)]
    data["materials"] = [{"code": c, "unit": "KG", "stock": "10", "price": "0.1"} for c in codes]
    for pair in data["jobs"].values():
        for job in pair.values():
            job["parts"] = dict.fromkeys(codes, "1")
    data["jobs"]["1"]["alternative"]["parts"][codes[0]] = "2"
    orders = [
        Switch(Payment(k, "buyer", "s", DAY, D(10), False), "maker", D(2), ("line",))
        for k in ["1", "2"]
    ]
    result = optimize(
        [Payment("old", "maker", "buyer", DAY - timedelta(days=1), D(30), True)],
        orders,
        {"line": D(2)},
        {"buyer": D(20)},
        DAY,
        END,
        max_loss_bps=10000,
        production=ProductionPlan.model_validate(data),
    )
    assert result.best.chosen == ["2"]
    assert result.best.production and result.best.production.total_cost == D("9.60")
