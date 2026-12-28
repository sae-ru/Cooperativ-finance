"""Costed backup decisions, correlated failures and exact cash conservation."""

import sys
from decimal import Decimal
from itertools import permutations
from random import Random

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint
from cooperative_clearing.modules.risk.domain.backup_economics import (
    BackupPolicy,
    Observation,
    _match,
    choose_backups,
)
from cooperative_clearing.modules.risk.domain.booking_accounts import (
    Account,
    Allocation,
    collect,
    release,
)
from cooperative_clearing.modules.risk.domain.production_incidents import (
    ContingencyPolicy,
    finance,
)


def experiment(**settings: object) -> JointExperiment:
    policy = {
        "warnings": [dict(start=12, months=3, lines=4)],
        "economics": {
            "groups": [dict(lines=[1, 2, 3, 4, 5, 6], risk_bps=10000)],
            "buyer_bps": 4000, "advance_units": 3, **settings,
        },
    }
    revision = {
        "booking_bps": 40, "rush_bps": 500,
        "selection": {"stability": {"contingency": policy}},
    }
    return JointExperiment.model_validate({
        "months": 16, "seed": 42, "income": 32, "cash": 240, "raw_cut_bps": 0,
        "routing": {"neighbors": 8},
        "demand": {
            "quiet_every": 4, "wait_months": 0, "recovery_months": 3,
            "shocks": [
                dict(start=5, months=7, lots=1),
                dict(start=12, months=1, lots=3, lines=4),
            ],
            "priority": {"forecast": {"revision": revision}},
        },
    })


def test_global_assignment_agrees_with_exhaustive_search_and_can_skip() -> None:
    rng = Random(32)
    assert _match([[10, 9], [8, 0]]) == [(0, 1), (1, 0)]
    assert _match([[0, 0]]) == []
    for n, m in ((1, 4), (3, 2), (4, 4)):
        for _ in range(20):
            weights = [[rng.randrange(6) for _ in range(m)] for _ in range(n)]
            pairs = _match(weights)
            assert len({r for r, _ in pairs}) == len({k for _, k in pairs}) == len(pairs)
            assert sum(weights[r][k] for r, k in pairs) == max(
                sum(weights[r][k] for r, k in enumerate(p) if k < m)
                for p in permutations(range(m + n), n)
            )


def test_profit_vs_reactive_substitution_and_protected_orders() -> None:
    policy = BackupPolicy.model_validate({
        "groups": [{"lines": [1, 2], "risk_bps": 9000}],
        "standby_bps": [10, 0, 250, 50] + [0] * 8,
    })

    def select(rule: BackupPolicy, history: list[list[Observation]], blind: bool = False) -> int:
        plan = choose_backups(
            rule, claims=[(False, 0, 0)], slots=[(1, 0), (2, 0), (3, 0)],
            warning=[0] + [3] * 11, neighbors=3, prices=rule.tariffs(10, Decimal(0)),
            margin=3, price=10, history=history, blind=blind,
        )
        return plan.selected[0].maker if plan.selected else 0

    assert select(policy, []) == 4
    assert select(policy, [], True) == 2
    assert select(policy.model_copy(update={"signal_bps": 0}), []) == 0
    assert select(policy.model_copy(update={"reactive_bps": 10000}), []) == 0
    row = [Observation(0, 0, 1, 1, Decimal(0))] * 12
    row[3] = Observation(0, 0, 0, 1, Decimal(3))
    assert select(policy, [row]) == 3
    row[0] = Observation(3, 0, 0, 0, Decimal(0))
    assert select(policy, [row] * 12) == 0
    # Equality with the threshold is insufficient, including on a priority lot.
    decision = choose_backups(
        BackupPolicy(minimum_bps=1200), claims=[(False, 0, 0)], slots=[(1, 0)],
        warning=[0] * 12, neighbors=1, prices=[Decimal(0)] * 12, margin=3, price=10,
        history=[],
    )
    assert decision.rejected == 1 and not decision.selected
    assert decision.best_rejected and decision.best_rejected.net == Decimal("1.2")
    protected = choose_backups(
        policy, claims=[(False, 0, 0), (True, 0, 2)], slots=[(1, 0)],
        warning=[0] * 12, neighbors=11, prices=[Decimal(0)] * 12, margin=3, price=10,
        history=[],
    )
    assert protected.selected[0].buyer == 1


def test_group_calendars_are_independent_and_overlap_by_minimum() -> None:
    rule = ContingencyPolicy.model_validate({
        "incidents": [dict(start=2, months=2, first_line=2, lines=2, remaining=1)],
        "economics": {
            "groups": [dict(lines=[1, 3, 7]), dict(lines=[2, 7, 8])],
            "warnings": [dict(group=2, start=1, months=1)],
            "incidents": [
                dict(group=1, start=2, months=2, remaining=2),
                dict(group=2, start=2, months=1),
            ],
        },
    })
    assert rule.limits(1) == [3] * 12
    assert rule.limits(1, warning=True)[:8] == [3, 0, 3, 3, 3, 3, 0, 0]
    assert rule.limits(2)[:8] == [2, 0, 1, 3, 3, 3, 0, 0]
    assert rule.limits(3)[:8] == [2, 1, 1, 3, 3, 3, 2, 3]
    assert rule.limits(4) == [3] * 12


@pytest.mark.parametrize("invalid", [
    dict(buyer_bps=10001), dict(refund_every=-1), dict(advance_units=True),
    dict(standby_bps=[10] * 11), dict(standby_bps=[10] * 11 + [True]),
    dict(groups=[dict(lines=[2, 2])]), dict(groups=[dict(lines=[0, 12])]),
    dict(groups=[dict(lines=[1, 2], risk_bps=-1)]),
    dict(incidents=[dict(group=2, start=1, months=1)]),
    dict(warnings=[dict(group=1, start=16, months=2)]),
    dict(groups=[dict(lines=[1, 2], extra=True)]),
])
def test_invalid_contracts(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        experiment(**invalid)


def test_advance_is_capped_and_refunded_without_rounding_or_minting_money() -> None:
    invoice = collect(Account(), Decimal("1.13"), 1)
    assert invoice.due == Decimal("0.13") and not invoice.change
    next_bill = collect(invoice, Decimal("0.07"), 1)
    assert next_bill.paid == Decimal("0.20") and next_bill.change == Decimal("0.8")
    funded = finance(
        installed=3, booked=1, flexible=2, orders=3, available_cash=20, working_cost=6,
        rate=Decimal("0.55"), budget=2, credit=Decimal(0), change=next_bill.change,
        advance_units=5,
    )
    assert funded.granted == 2 and funded.cash_draw == 2
    assert funded.credit == Decimal("1.70")
    returned = release(Allocation(maker=next_bill), next_bill.change, funded.credit)
    assert returned.cash_back == 1 and returned.maker.change == Decimal("0.70")
    assert collect(returned.maker, Decimal("0.70"), 0).due == 0
    assert collect(returned.buyer, Decimal("0.70"), 0).due == Decimal("0.70")


def test_observations_stop_before_current_failure_and_control_ignores_only_common_risk() -> None:
    alert = compare_joint(experiment())
    failure = compare_joint(experiment(incidents=[dict(group=1, start=12, months=3)]))
    plan, actual = alert.trials[-1], failure.trials[-1]
    assert plan.timeline[:11] == actual.timeline[:11]
    x, y = plan.timeline[11].incident, actual.timeline[11].incident
    assert x and y and x.economics and y.economics
    assert x.economics.decision == y.economics.decision
    assert x.totals.made == 0 and y.totals.made > 0
    assert all(r.maker > 6 for r in y.routes)
    assert y.economics.decision.shared and y.economics.decision.rejected
    assert y.economics.incidents == [1] and not x.economics.incidents
    stress = failure.forecast_stress
    assert stress and stress.contingency
    blind = stress.contingency.blind
    assert blind and blind.emergency and stress.issued.emergency
    assert blind.emergency.installed == stress.issued.emergency.installed
    assert blind.emergency.standby_lost > stress.issued.emergency.standby_lost
    all_slots = stress.contingency.unfiltered
    assert all_slots and all_slots.economics and all_slots.economics.selected_shared > 0
    assert stress.issued.economics
    assert not stress.issued.emergency.credit
    assert stress.issued.economics.totals.refunded > 0
    retained = stress.contingency.retained
    assert retained and retained.economics and not retained.economics.totals.refunded


def test_costs_belong_to_actual_contract_parties_and_reconcile_each_month() -> None:
    trial = compare_joint(experiment(standby_bps=[25] * 12)).trials[-1]
    last = [Allocation()] * 12
    tied = [Decimal(0)] * 12
    for m in trial.timeline:
        f, row = m.forecast, m.incident
        assert f and f.costs and row and row.economics
        assert row.economics.totals.buyer.fee == f.costs.booking * Decimal("0.4")
        assert row.economics.totals.maker.fee == f.costs.booking * Decimal("0.6")
        for i, (cur, old) in enumerate(zip(row.economics.lines, last, strict=True)):
            customer = sum(r.buyer == i + 1 for r in row.routes)
            producer = sum(r.maker == i + 1 for r in row.routes)
            assert cur.buyer.fee / Decimal("0.4") - cur.maker.fee / Decimal("0.6") == (
                (customer - producer) * Decimal("0.025")
            )
            account = row.lines[i]
            assert tied[i] + account.cash_draw + cur.rush_change == (
                account.credit + cur.refunded + account.paid
            )
            tied[i] = account.credit
            for a, b in ((old.buyer, cur.buyer), (old.maker, cur.maker)):
                assert a.due + b.fee == b.paid + b.due
                assert 0 <= b.change < 1
            assert old.maker.change + cur.maker.draw + cur.refunded == (
                cur.maker.change + cur.maker.paid + cur.cash_back + cur.rush_change
            )
        last = row.economics.lines
    assert not any(tied)


def test_cli_passes_groups_quotes_and_explicit_zeros(monkeypatch: pytest.MonkeyPatch) -> None:
    from cooperative_clearing import cli
    from cooperative_clearing.modules.clearing.stress import simulation

    captured: dict[str, object] = {}

    def collect_options(**options: object) -> dict[str, object]:
        captured.update(options)
        return {}

    monkeypatch.setattr(simulation, "run_stress", collect_options)
    monkeypatch.setattr(sys, "argv", [
        "coopctl", "stress-clearing", "--refund-every", "0", "--booking-buyer-bps", "0",
        "--infrastructure-group", "7500", "1", "4", "7",
        "--infrastructure-incident", "1", "12", "2", "0",
        "--standby-bps", *(["12"] * 12),
    ])
    cli.main()
    econ = dict(
        refund_every=0, buyer_bps=0, standby_bps=[12] * 12,
        groups=[dict(lines=[1, 4, 7], risk_bps=7500)],
        incidents=[dict(group=1, start=12, months=2, remaining=0)],
    )
    assert captured["demand_options"] == {"priority": {
        "forecast": {"revision": {"selection": {"stability": {"contingency": {"economics": econ}}}}}
    }}
