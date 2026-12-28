"""Advance assignment, independent warning and failure calendars and paid expansion."""

import sys
from decimal import Decimal

import pytest
from pydantic import TypeAdapter, ValidationError

from cooperative_clearing.modules.clearing.stress.contingency import Contingency
from cooperative_clearing.modules.clearing.stress.forecast import Schedule
from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    Output,
    compare_joint,
)
from cooperative_clearing.modules.risk.domain.coordination import Sale
from cooperative_clearing.modules.risk.domain.production_incidents import (
    ContingencyPolicy,
    Emergency,
    assign_backups,
    finance,
)
from cooperative_clearing.modules.risk.domain.redistribution import Terms

AREA = {"start": 12, "months": 3, "lines": 4, "remaining": 0}


def experiment(**options: object) -> JointExperiment:
    return JointExperiment.model_validate(
        {
            "seed": 42,
            "months": 16,
            "income": 32,
            "cash": 240,
            "raw_cut_bps": 0,
            "routing": {"neighbors": 8},
            "demand": {
                "quiet_every": 4,
                "wait_months": 0,
                "recovery_months": 3,
                "shocks": [
                    dict(start=5, months=7, lots=1),
                    dict(start=12, months=1, lots=3, lines=4),
                ],
                "priority": {
                    "forecast": {"revision": {"selection": {"stability": {"contingency": options}}}}
                },
            },
        }
    )


def pay(
    cash: int,
    *,
    credit: str = "0",
    budget: int = 1,
    rate: str = "0.1",
    installed: int = 3,
    flexible: int = 3,
) -> Emergency:
    return finance(
        installed=installed,
        booked=1,
        flexible=flexible,
        orders=3,
        available_cash=cash,
        working_cost=6,
        budget=budget,
        rate=Decimal(rate),
        credit=Decimal(credit),
    )


def test_rush_paid_before_sales_preserves_whole_cash_and_individual_credit() -> None:
    first = pay(19)
    assert first.granted == 2 and first.cash_draw == 1
    assert first.paid == Decimal("0.2") and first.credit == Decimal("0.8")
    next_bill = pay(18, credit="0.8")
    assert next_bill.granted == 2 and next_bill.cash_draw == 0
    assert next_bill.credit == Decimal("0.6")
    assert pay(18).granted == 1
    assert pay(12).unfunded == 2
    assert pay(100, rate="0.60").granted == 1
    assert pay(100, budget=0, credit="0.8").unfunded == 2
    assert pay(100, rate="0", budget=0).granted == 2
    assert pay(100, flexible=0).physical_denied == 2
    failed = pay(100, installed=0)
    assert failed.broken == 1 and failed.physical_denied == 3
    assert failed.unfunded == failed.paid == failed.granted == 0


def test_backup_matching_respects_compatibility_priority_and_other_buyers() -> None:
    urgent = [0, 1, 0, 0]
    forecast = [1, 1, 1, 3]
    assert not assign_backups(forecast, forecast, [0, 0, 3, 3], 0, 1, urgent)
    orders = assign_backups(forecast, forecast, [0, 0, 3, 3], 3, 1, urgent)
    assert [(r.buyer, r.maker, r.planned) for r in orders] == [(2, 3, 1)]
    assert not assign_backups(forecast, forecast, [0] * 4, 3, 2, urgent)
    # Buyer 1 can only reach line 3. Move the flexible assignment to line 4.
    orders = assign_backups([1] * 4, [1] * 4, [0, 0, 3, 3], 2, 1, urgent)
    assert {(r.buyer, r.maker) for r in orders} == {(1, 3), (2, 4)}


@pytest.mark.parametrize(
    ("local", "stock", "working_cash", "wallet", "reason"),
    [
        (2, 25, 100, 100, "LOCAL"),  # Unfunded local expansion takes priority.
        (1, 0, 100, 100, "STOCK"),
        (1, 25, 12, 100, "MAKER"),  # One short before today's revenue.
        (1, 25, 13, 21, "BUYER"),  # Today's wage cannot fund the protected floor.
        (1, 25, 13, 22, "DELIVERED"),
    ],
)
def test_backups_require_spare_equipment_inputs_and_prior_funding(
    local: int, stock: int, working_cash: int, wallet: int, reason: str
) -> None:
    signal = [dict(start=1, months=1, lines=1)]
    spec = experiment(warnings=signal, incidents=signal, rush_budget=0)
    assert spec.contingency
    schedule = Schedule([[1] * 12], [[1] * 12], [], [], [[3] * 12])
    ledger = Contingency(spec, schedule, Terms(10, 4, 2, 1, 1, 2), spec.contingency, "ISSUED")
    assert ledger.plans[0][0].maker == 2
    orders = [1, local] + [1] * 10
    cash = [100] * 12
    cash[1] = working_cash
    ledger.open(0, cash, [0] * 12, [0] * 12, 0, orders)
    assert ledger.lines[1].unfunded == local - 1
    sales = [Sale(0, 0, 0, 0, 0, 0, 0, 0)] + [Sale(1, 0, 10, 0, 6, 0, 0, 0)] * 11
    output = Output(0, stock + 11, stock, 11, 0, 0, 0, 0, 0, sales)
    wallets = [wallet] + [100] * 11
    cash[1] += 4  # Net proceeds of the maker's own sale.
    after, log = ledger.dispatch(0, output, cash, wallets, orders)
    delivered = int(reason == "DELIVERED")
    assert log.routes[0].status == reason and log.routes[0].delivered == delivered
    assert after.produced == 11 + delivered and after.remaining == stock - delivered
    assert wallets[0] == wallet - 10 * delivered and wallets[2] == 100 + 2 * delivered
    assert cash[1] == working_cash + 4 + 3 * delivered


def test_warning_is_visible_before_assignment_but_real_failure_is_not() -> None:
    warned = compare_joint(experiment(warnings=[AREA], incidents=[AREA]))
    false = compare_joint(experiment(warnings=[AREA]))
    hidden = compare_joint(experiment(incidents=[AREA]))
    x, y = warned.forecast_stress, false.forecast_stress
    assert x and y and x.selection and y.selection
    assert x.selection.timeline[:12] == y.selection.timeline[:12]
    a, b, c = (r.trials[-1].timeline for r in (warned, false, hidden))
    assert a[:11] == b[:11] == c[:11]
    issued, missed, surprise = a[11].incident, b[11].incident, c[11].incident
    assert issued and missed and surprise
    assert [(r.buyer, r.maker, r.planned) for r in issued.routes] == [
        (r.buyer, r.maker, r.planned) for r in missed.routes
    ]
    assert issued.totals.standby > 0 and issued.totals.made > 0
    assert not missed.totals.made and missed.totals.standby_cost > 0
    assert all(r.status == "NOT_NEEDED" for r in missed.routes)
    assert not surprise.routes
    assert c[12].incident and c[12].incident.routes
    assert x.contingency
    assert x.contingency.reactive.emergency and not x.contingency.reactive.emergency.standby
    assert x.contingency.intact.emergency and x.contingency.intact.emergency.broken == 0
    assert x.contingency.external.emergency and x.contingency.external.emergency.unfunded == 0


def test_common_failure_stops_all_variants_and_recovery_reopens_lines() -> None:
    events = [dict(start=12, months=2), dict(start=13, months=2, lines=6, remaining=1)]
    spec = experiment(incidents=events, warnings=[AREA])
    assert spec.contingency and spec.contingency.limits(13) == [0] * 12
    for path in compare_joint(spec).trials:
        for k, row in enumerate(path.timeline):
            assert 0 <= row.produced <= sum(spec.contingency.limits(k + 1))
            assert row.capacity_gap is not None and row.demand
            assert row.demand.arrivals + row.demand.additional == (
                row.produced + row.capacity_gap + row.buy_gap + row.finance_gap + row.material_gap
            )
        stop, stop2, restart = path.timeline[11:14]
        assert stop.produced == stop2.produced == 0
        assert restart.produced > 0
        if path.forecast:
            assert stop.forecast and stop.forecast.costs and stop.incident
            f, a = stop.forecast, stop.incident.totals
            assert a.broken == f.reserved and a.standby_lost == a.standby > 0
            assert all(r.status == "EQUIPMENT" for r in stop.incident.routes)
            assert f.costs and f.costs.booking > 0 and f.costs.rush == a.cash_draw == 0
            assert f.protected == f.used == f.quota == 0


def test_real_cash_stock_fees_and_no_duplicate_delivery_across_the_four_plans() -> None:
    spec = experiment(incidents=[AREA], warnings=[AREA])
    report = compare_joint(spec)
    for trial in report.trials[-4:]:
        assert (
            trial.demand and trial.demand.priority and trial.forecast and trial.forecast.emergency
        )
        if trial.mode.startswith("RESERVED"):
            assert not trial.demand.priority.totals.displaced
        assert spec.routing
        stock = 12 * spec.routing.initial
        cash = 12 * (spec.cash + spec.wallet) - stock * 4
        previous = [Decimal(0)] * 12
        for row in trial.timeline:
            assert row.routing and row.coordination and row.forecast and row.incident
            r, c, f, a = row.routing, row.coordination, row.forecast, row.incident.totals
            assert f.costs and f.physical and f.lines
            assert f.costs.rush == a.paid == a.granted * Decimal("0.1")
            assert f.physical.denied == a.physical_denied + a.unfunded
            assert f.physical.denied == f.physical.unmet + f.physical.rerouted
            assert f.physical.own + f.used == row.produced
            assert a.made == a.received == sum(r.delivered for r in row.incident.routes)
            assert stock + row.delivered == row.stock + c.owned + row.produced
            assert cash + row.income == (
                row.cash
                + row.wallet
                + row.rebuilt
                + row.premium
                + r.paid
                + r.freight
                + 4 * (row.produced - c.used + c.bought)
                + a.cash_draw
            )
            stock, cash = row.stock + c.owned, row.cash + row.wallet
            for i, (e, p) in enumerate(zip(row.incident.lines, f.lines, strict=True)):
                assert previous[i] + e.cash_draw == e.credit + e.paid
                previous[i] = e.credit
                assert e.made <= p.used <= p.quota
                assert p.own + p.used <= p.available <= e.installed
        summary = trial.forecast.emergency
        assert summary.cash_draw == summary.paid + summary.credit
        assert summary.credit == sum(previous)
        assert trial.produced == sum(m.produced for m in trial.timeline)


def test_zero_budget_replays_exactly_and_legacy_reports_omit_incident_fields() -> None:
    spec = experiment(rush_budget=0)
    stress = compare_joint(spec).forecast_stress
    assert stress and stress.contingency
    assert stress.issued == stress.contingency.zero_budget
    assert stress.issued.emergency and stress.issued.emergency.unfunded > 0
    params = spec.model_dump()
    del params["demand"]["priority"]["forecast"]["revision"]["selection"]["stability"][
        "contingency"
    ]
    legacy = compare_joint(JointExperiment.model_validate(params))
    data = TypeAdapter(JointReport).dump_python(legacy, mode="json")
    assert "contingency" not in data["forecast_stress"]
    assert "emergency" not in data["forecast_stress"]["issued"]
    assert "incident" not in data["trials"][-1]["timeline"][0]


@pytest.mark.parametrize(
    "options",
    [
        {"anticipate": 1},
        {"remember": "false"},
        {"rush_budget": -1},
        {"rush_budget": True},
        {"incidents": []},
        {"warnings": [dict(start=16, months=2)]},
        {"incidents": [dict(start=2, months=2, first_line=12, lines=2)]},
        {"incidents": [dict(start=2, months=2, remaining=4)]},
        {"incidents": [dict(start=2, months=2, extra=True)]},
    ],
)
def test_reject_invalid_events(options: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        experiment(**options)


def test_cli_keeps_separate_signal_and_incident_lists(monkeypatch: pytest.MonkeyPatch) -> None:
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
            "--rush-budget",
            "0",
            "--warnings-only",
            "--equipment-warning",
            "12",
            "3",
            "1",
            "4",
            "0",
            "--equipment-incident",
            "12",
            "3",
            "1",
            "12",
            "0",
        ],
    )
    cli.main()
    settings = dict(
        rush_budget=0,
        remember=False,
        warnings=[dict(AREA, first_line=1)],
        incidents=[dict(AREA, first_line=1, lines=12)],
    )
    assert ContingencyPolicy.model_validate(settings).limits(12) == [0] * 12
    assert captured["demand_options"] == {
        "priority": {
            "forecast": {"revision": {"selection": {"stability": {"contingency": settings}}}}
        }
    }
