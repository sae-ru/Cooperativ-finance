"""Funding recommendations are not cash. A premium can displace a trade payment."""

from decimal import Decimal as D
from itertools import permutations

import pytest

from cooperative_clearing.modules.risk.domain.insurance import Claim, InsuranceRules
from cooperative_clearing.modules.risk.domain.premiums import (
    Contributor,
    assess_funding,
    capped_split,
)
from cooperative_clearing.shared.domain.errors import DomainError

RULES = InsuranceRules(
    target=D(100),
    floor=D(10),
    deductible=D(1),
    share_bps=8000,
    claim_limit=D(30),
    group_limit=D(80),
)


def test_weights_redistribute_at_capacity_with_stable_rounding() -> None:
    for order in permutations("abc"):
        weights = {k: {"a": 1, "b": 3, "c": 2}[k] for k in order}
        caps = {"a": 100, "b": 2, "c": 100}
        assert capped_split(weights, caps, 12) == {"a": 3, "b": 2, "c": 7}
        assert capped_split(weights, caps, 300) == caps
        assert capped_split(dict.fromkeys(order, 1), caps, 1) == {"a": 1, "b": 0, "c": 0}
    assert capped_split({}, {}, 15) == {}


def test_current_claims_holds_and_new_wave_share_one_lifetime_limit() -> None:
    people = [Contributor(k, "g", D(100)) for k in "abc"]
    # Ten already reserved, 14 still admissible, at most another 56 for this group.
    report = assess_funding(
        RULES,
        2,
        D(50),
        D(10),
        people,
        [Claim("one", "g", D(31), D(10))],
        {"g": D(10)},
    )
    assert report.outstanding == 14
    assert report.shock == 56 and report.required == 90
    assert report.shortfall == 40 and report.proposed == 40
    assert report.state == "SHORT"
    assert [p.amount for p in report.members] == [D("13.34"), D("13.33"), D("13.33")]
    assert report.unfunded == 0 and report.above_target == 0


def test_never_count_promises_or_hide_deficit_above_authorized_target() -> None:
    people = [
        Contributor("healthy", "g", D(100), committed=D(20)),
        Contributor("late", "g", D(1000), blocked="OVERDUE"),
        Contributor("poor", "g", D("0.03")),
        Contributor("idle", "k", D(200), blocked="UNASSIGNED"),
    ]
    plan = assess_funding(
        RULES,
        2,
        D(80),
        D(0),
        people,
        [Claim("c", "k", D(51))],
        {},
        pending=D(3),
    )
    assert plan.required == 120 and plan.above_target == 20 and plan.state == "CEILING"
    assert plan.shortfall == 40 and plan.proposed == 5 and plan.unfunded == 35
    assert {v.member_id: v.amount for v in plan.members} == {
        "late": 0,
        "idle": 0,
        "poor": 0,
        "healthy": 5,
    }
    assert assess_funding(RULES, 2, D(99), D(0), people, [], {}, pending=D(2)).proposed == 0


def test_risk_weight_and_protected_budget_are_independent() -> None:
    people = [
        Contributor("high", "g", D(200), exposure=D(31), impact=D(30)),
        Contributor("low", "g", D(200)),
    ]
    plan = assess_funding(RULES, 0, D(30), D(0), people, [], {})
    assert [(p.weight, p.amount) for p in plan.members] == [(D(90), D(30)), (D(30), D(10))]
    assert plan.shortfall == 40
    assert assess_funding(RULES, 0, D(70), D(0), people, [], {}).state == "SUFFICIENT"
    assert assess_funding(RULES, 0, D(70), D(0), people, [], {}, deferred=1).state == "REVIEW"
    for bad in (people * 2, [Contributor("a", "g", D("-1"))]):
        with pytest.raises(DomainError):
            assess_funding(RULES, 0, D(0), D(0), bad, [], {})
    with pytest.raises(DomainError):
        assess_funding(RULES, 0, D(0), D(1), people, [], {})


def test_comparison_debits_one_budget_and_separates_direct_displacement_from_lag() -> None:
    from cooperative_clearing.modules.clearing.stress.premiums import (
        PremiumExperiment,
        compare_premiums,
    )

    spec = PremiumExperiment(months=24, seed=90, income=5, cash=30)
    report = compare_premiums(spec)
    assert report == compare_premiums(spec)
    control, flat, risk, dynamic = report.trials
    assert not control.premium and not control.extra and not control.direct
    assert flat.direct > 0 and risk.extra > 0 and flat.defaults > 0
    assert flat.first and flat.first.paid < flat.first.due
    assert dynamic.direct == 0 and dynamic.premium > 0
    assert len({t.loss for t in report.trials}) == 1
    for t in report.trials:
        assert len(t.timeline) == 24
        assert t.premium == sum(m.premium for m in t.timeline)
        assert t.loss == t.personal + t.indemnity + t.uncovered
        assert t.extra == sum(m.extra for m in t.timeline)
        assert t.defaults == sum(m.defaults for m in t.timeline)
        assert t.short_months == sum(m.balance < m.required for m in t.timeline)
        cash, fund, depleted = 12 * spec.cash, spec.initial, 0
        for row in t.timeline:
            cash += row.income - row.premium - row.rebuilt
            fund += row.premium - row.indemnity
            depleted += row.personal - row.rebuilt
            assert 0 <= row.cash == cash
            assert 0 <= row.balance == fund <= spec.rules.target
            assert 0 <= row.depleted == depleted
            assert 0 <= row.extra <= row.missed <= 12 * 30
            assert 0 <= row.direct <= row.premium <= spec.premium
            assert 0 <= row.outstanding <= row.uncovered
            assert row.required >= spec.rules.floor + row.outstanding


def test_no_cash_no_hidden_gifts_and_no_unrelated_default_attribution() -> None:
    from pydantic import ValidationError

    from cooperative_clearing.modules.clearing.stress.premiums import (
        PremiumExperiment,
        compare_premiums,
    )

    for trial in compare_premiums(PremiumExperiment(months=12, cash=0, income=0)).trials:
        assert not trial.premium and not trial.rebuilt and not trial.extra
        assert not trial.direct and trial.arrears == 12 * 12 * 30
        assert trial.first is None
    spec = PremiumExperiment(months=12, initial=0, rules=RULES.model_copy(update={"cap_bps": 0}))
    control, _, _, protected = compare_premiums(spec).trials
    assert control.timeline == protected.timeline and not protected.premium
    for invalid in ({"cap_bps": 10001}, {"cash": -1}, {"income": True}, {"buffer": -1}):
        with pytest.raises(ValidationError):
            PremiumExperiment.model_validate(invalid)


def test_demand_uses_only_prior_incidents_and_no_spend_above_plan() -> None:
    from cooperative_clearing.modules.clearing.stress.premiums import (
        PremiumExperiment,
        compare_premiums,
    )

    a, b = [
        compare_premiums(
            PremiumExperiment(months=12, seed=s, income=100, cash=300, initial=0, premium=1000)
        )
        for s in (1, 2)
    ]
    for trial_a, trial_b in zip(a.trials, b.trials, strict=True):
        # Before any loss: 60 protected + one group of four max claims at 90.
        assert trial_a.timeline[0].premium == trial_b.timeline[0].premium
        assert trial_a.timeline[0].premium in (0, 420)
    assert a.trials[-1].timeline[0].premium == 420
    assert any(m.outstanding > 0 or m.loss for m in a.trials[-1].timeline)


def test_larger_orders_can_consume_the_previous_months_buffer() -> None:
    from cooperative_clearing.modules.clearing.stress.premiums import (
        PremiumExperiment,
        compare_premiums,
    )

    stress = PremiumExperiment(months=60, surge=40)
    control, _, _, protected = compare_premiums(stress).trials
    assert not protected.direct and protected.extra > 0
    assert any(r.missed > 0 for r in control.timeline)
    assert protected.first and protected.first.premium == 0
    assert not control.defaults and not control.extra


def test_exhausted_group_rights_cannot_appear_to_be_full_protection() -> None:
    plan = assess_funding(RULES, 0, D(100), D(0), [Contributor("a", "g", D(100))], [], {"g": D(80)})
    assert plan.state == "LIMITED" and plan.exhausted_groups == 1
    assert plan.proposed == 0 and plan.shock == 0


def test_premium_cli_reproduces_the_posted_experiment(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import sys

    from cooperative_clearing.cli import main

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coopctl",
            "stress-clearing",
            "--insurance-premiums",
            "--seed",
            "38",
            "--insurance-months",
            "12",
            "--premium-income",
            "0",
            "--premium-surge",
            "20",
            "--premium-cap-bps",
            "0",
        ],
    )
    main()
    result = json.loads(capsys.readouterr().out)["insurance_premiums"]
    assert result["experiment"]["surge"] == 20
    assert result["experiment"]["income"] == 0
    assert result["trials"][-1]["premium"] == 0
    assert len(result["trials"][-1]["timeline"]) == 12
    monkeypatch.setattr(sys, "argv", ["coopctl", "stress-clearing", "--premium-income", "-1"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_signed_budget_fraction_including_zero_and_legacy_fingerprints() -> None:
    from pydantic import ValidationError

    assert "cap_bps" not in RULES.model_dump(mode="json")
    for invalid in (True, -1, 10_001, "2000"):
        with pytest.raises(ValidationError):
            InsuranceRules.model_validate({**RULES.model_dump(), "cap_bps": invalid})
    for bps in (0, 1000, 10_000):
        limited = InsuranceRules.model_validate({**RULES.model_dump(), "cap_bps": bps})
        assert limited.model_dump(mode="json")["cap_bps"] == bps
        plan = assess_funding(limited, 2, D(0), D(0), [Contributor("a", "g", D(12))], [], {})
        assert plan.cap_bps == bps and plan.proposed == D(12) * bps / 10_000
