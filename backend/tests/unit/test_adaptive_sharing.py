"""Adaptive compensation stays cash-backed and respects all three constituencies."""

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.risk.domain.adaptive_sharing import Conditions
from cooperative_clearing.modules.risk.domain.gain_sharing import (
    Participant,
    SharingRules,
    distribute,
)


def rules(**params: int) -> SharingRules:
    return SharingRules.model_validate({"pool_bps": 8000, "reserve_lots": 6, "adaptive": params})


def test_reserve_responds_to_spend_and_delays_then_releases_gradually() -> None:
    policy = rules(window=3)
    people = {"maker": Participant(100, 100, 100), "customer": Participant(0, -25, 0)}
    first = distribute(policy, 10, people, conditions=Conditions(orders=10))
    assert first.dynamic and first.dynamic.target == 25
    assert first.totals.paid == 25 and first.totals.balance == 25
    people["customer"] = Participant(0, 0, 0)
    delayed = distribute(
        policy,
        10,
        people,
        conditions=Conditions(orders=10, postponed=8),
        opening=25,
        previous_target=25,
        recent_paid=[25],
    )
    assert delayed.dynamic and delayed.dynamic.target == 48
    calm = distribute(
        policy,
        10,
        people,
        conditions=Conditions(orders=10),
        previous_target=48,
        opening=48,
        recent_paid=[99, 0, 0],
    )
    assert calm.dynamic and calm.dynamic.target == 38
    assert calm.totals.balance == 38 and calm.totals.dividends == calm.totals.contributed + 10
    assert (
        distribute(
            policy, 10, people, conditions=Conditions(orders=10), recent_paid=[70]
        ).totals.balance
        == 60
    )


def test_producer_pressure_reduces_rate_without_crossing_approved_ceiling() -> None:
    people = {"maker": Participant(100, 100, 100)}
    policy = rules()
    decision = distribute(
        policy, 10, people, opening=60, conditions=Conditions(orders=10, finance_gap=10)
    )
    assert decision.dynamic and decision.dynamic.rate_bps == 4000
    assert decision.totals.contributed == 40
    people["v"] = Participant(0, -110, 0)
    short = distribute(policy, 10, people, conditions=Conditions(orders=10, finance_gap=10))
    assert short.dynamic and short.dynamic.rate_bps == 8000
    assert short.totals.unpaid == 30 and short.totals.balance == short.dynamic.insurance == 0


def test_new_premium_never_uses_opening_reserve_or_personal_headroom_twice() -> None:
    policy = rules(insurance_bps=5000)
    env = Conditions(orders=3, fund_gap=90, premium_room=6, cap_bps=2500)
    people = {"maker": Participant(100, 100, 100, premium_base=120, premium=8)}
    trial = distribute(policy, 10, people, conditions=env)
    # 8 + topup <= (120 - 80 + topup) * 25% -> at most 2 whole ticks.
    assert trial.dynamic and trial.dynamic.insurance == 2
    assert trial.lines["maker"].insurance == 2
    people["maker"] = Participant(100, 100, 100, premium_base=220, premium=8)
    limited = distribute(policy, 10, people, conditions=env)
    assert limited.dynamic and limited.dynamic.insurance == 6
    old = distribute(
        policy,
        10,
        {"maker": Participant(0, 100, 100, premium_base=100)},
        opening=50,
        conditions=env,
    )
    assert old.dynamic and old.dynamic.insurance == 0 and old.totals.dividends == 50
    no_gap = distribute(
        policy, 10, people, conditions=Conditions(orders=3, premium_room=6, cap_bps=2500)
    )
    assert no_gap.dynamic and not no_gap.dynamic.insurance


def test_targeted_support_is_net_of_compensation_then_equal_dividends() -> None:
    policy = rules(priority_bps=5000, insurance_bps=0)
    people = {
        "m": Participant(100, 100, 100),
        "buyer": Participant(0, -5, 0, wallet=0, floor=5, buyer_need=10),
        "p": Participant(0, 0, 0, maker_need=10),
    }
    result = distribute(policy, 10, people, conditions=Conditions(orders=3))
    assert (
        result.dynamic and result.dynamic.buyer_support == 5 and result.dynamic.maker_support == 10
    )
    assert result.lines["buyer"].compensation == 5
    assert result.lines["p"].maker_support == 10
    assert result.totals.dividends == 55
    assert sum(m.net for m in result.lines.values()) + result.totals.balance == 0
    assert result == distribute(
        policy, 10, dict(reversed(list(people.items()))), conditions=Conditions(orders=3)
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"window": 0},
        {"priority_bps": 10001},
        {"insurance_bps": -1},
        {"window": True},
        {"unknown": 5},
    ],
)
def test_strict_policy(bad: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        rules(**bad)


def test_closed_loop_replay_and_participant_and_fund_ledgers() -> None:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint

    spec = JointExperiment.model_validate(
        {"months": 60, "seed": 42, "routing": {"sharing": {"adaptive": {}}}}
    )
    report = compare_joint(spec)
    assert [r.mode for r in report.trials[1::2]] == ["LOCAL", "SAFE", "SHARED", "BALANCED"]
    local, _, fixed, run = report.trials[1::2]
    assert fixed.produced == 785 and local.produced == 643
    assert run.audit and run.audit.sharing and run.audit.sharing.adaptive
    a = run.audit.sharing.adaptive
    assert a.insurance > 0 and a.buyer_support > 0 and a.maker_support > 0
    assert sum(m.sharing.insurance or 0 for m in run.audit.members if m.sharing) == a.insurance
    assert (
        len({r.routing.dynamic.target for r in run.timeline if r.routing and r.routing.dynamic}) > 1
    )
    assert (
        len({r.routing.dynamic.rate_bps for r in run.timeline if r.routing and r.routing.dynamic})
        > 1
    )
    for trial in report.trials[-2:]:
        pool = 0
        insurance = spec.initial
        liquid = 12 * (spec.cash + spec.wallet - 4)
        for m in trial.timeline:
            assert m.routing and m.routing.dynamic and m.routing.sharing and m.coordination
            d, s = m.routing.dynamic, m.routing.sharing
            assert d.insurance <= min(d.fund_gap, d.premium_room, m.premium, s.contributed // 4)
            assert 0 <= s.balance <= d.target <= 20 and 0 <= d.rate_bps <= 7500
            if trial.mode.endswith("_CONTROL"):
                assert not (d.insurance or m.premium)
            pool += (
                s.contributed
                - s.paid
                - s.dividends
                - d.buyer_support
                - d.maker_support
                - d.insurance
            )
            assert pool == s.balance
            liquid += m.income - m.premium - m.rebuilt - m.routing.paid - m.routing.freight
            liquid -= 4 * (m.produced - m.coordination.used + m.coordination.bought)
            assert liquid == m.cash + m.wallet + s.balance
            insurance += m.premium - m.indemnity
            assert insurance == m.balance and m.premium <= spec.premium
    chosen = next(p for p in report.trials if p.mode == report.recommended)
    assert not chosen.objections and chosen.audit and not chosen.audit.breaches
    assert (
        chosen.buy_gap <= local.buy_gap
        and chosen.arrears <= local.arrears
        and chosen.uncovered <= local.uncovered
    )


def test_current_shock_and_future_months_cannot_set_the_target() -> None:
    from cooperative_clearing.modules.clearing.stress.insurance import Shock, _tape
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, replay

    spec = JointExperiment.model_validate({"months": 24, "routing": {"sharing": {"adaptive": {}}}})
    tape = _tape(spec)
    before = replay(spec, tape).trials[-1].timeline
    tape[14] = [Shock(i, 150, 0, True) for i in range(4)]
    after = replay(spec, tape).trials[-1].timeline
    assert before[:14] == after[:14] and before[14].routing == after[14].routing


def test_selection_requires_all_guards_and_breaks_output_tie_on_uncovered_loss() -> None:
    from dataclasses import replace

    from cooperative_clearing.modules.clearing.stress.joint import (
        JointExperiment,
        compare_joint,
        objections,
    )

    spec = JointExperiment.model_validate(
        {"months": 12, "seed": 102, "routing": {"sharing": {"adaptive": {}}}}
    )
    result = compare_joint(spec)
    local, safe, fixed, balanced = result.trials[1::2]
    assert safe.produced > balanced.produced == fixed.produced > local.produced
    assert safe.objections == ["PERSONAL", "BUYERS"]
    assert fixed.objections == balanced.objections == []
    assert balanced.uncovered < fixed.uncovered and result.recommended == "BALANCED"
    assert objections(replace(balanced, uncovered=local.uncovered + 1), local) == ["INSURANCE"]
    assert objections(replace(balanced, arrears=local.arrears + 1), local) == ["PRODUCERS"]
    assert objections(replace(balanced, produced=local.produced), local) == ["OUTPUT"]


def test_both_roles_share_one_cash_need_and_zero_ceiling_releases_no_phantom_money() -> None:
    result = distribute(
        SharingRules.model_validate({"reserve_lots": 0, "adaptive": {"priority_bps": 10000}}),
        10,
        {
            "m": Participant(100, 100, 100),
            "both": Participant(0, -2, 0, buyer_need=6, maker_need=8),
        },
        conditions=Conditions(orders=2),
    )
    both = result.lines["both"]
    assert (both.compensation, both.buyer_support, both.maker_support) == (2, 4, 2)
    assert result.totals.dividends == 67 and not result.totals.balance


def test_response_schema_defines_the_reasons_that_the_client_can_render() -> None:
    from pydantic import TypeAdapter

    from cooperative_clearing.modules.clearing.stress.joint import JointTrial

    reasons = TypeAdapter(JointTrial).json_schema()["properties"]["objections"]
    assert set(reasons["anyOf"][0]["items"]["enum"]) == {
        "PERSONAL",
        "BUYERS",
        "PRODUCERS",
        "INSURANCE",
        "OUTPUT",
        "WAIT",
        "LOST",
        "COST",
        "CAPACITY_COST",
        "BOOKING_DEBT",
        "DISPLACED",
        "URGENT",
        "ENTRY",
        "VALUE",
        "BASELINE",
    }


def test_balanced_cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import json
    import sys

    from cooperative_clearing.cli import main

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coopctl",
            "stress-clearing",
            "--balance-gains",
            "--insurance-months",
            "12",
            "--sharing-window",
            "4",
            "--insurance-share-bps",
            "3000",
            "--priority-bps",
            "6000",
        ],
    )
    main()
    report = json.loads(capsys.readouterr().out)["joint_crisis"]
    assert report["experiment"]["routing"]["sharing"]["adaptive"] == {
        "window": 4,
        "insurance_bps": 3000,
        "priority_bps": 6000,
    }
    assert report["trials"][-1]["mode"] == "BALANCED"
