"""Local mutual indemnity, independent receipts and serial contingent losses."""

from decimal import Decimal as D
from itertools import permutations

import pytest
from pydantic import ValidationError

from cooperative_clearing.modules.risk.domain.insurance import (
    Claim,
    InsuranceRules,
    allocate,
    missing_collateral,
)
from cooperative_clearing.shared.domain.errors import DomainError


def rules() -> InsuranceRules:
    return InsuranceRules(
        target=D(150),
        floor=D(20),
        deductible=D(10),
        share_bps=8000,
        claim_limit=D(60),
        group_limit=D(90),
    )


def test_only_net_uninsured_loss_is_eligible_and_prior_payments_use_the_cap() -> None:
    claim = Claim("x", "p", D("50.009"), D("12"))
    # Already paid 12 is included in the 70 spent by this group.
    assert allocate(rules(), [claim], {"p": D(70)}, D(110), 2) == {"x": D(20)}
    assert allocate(rules(), [claim], {"p": D(84)}, D(110), 2) == {"x": 6}
    assert allocate(rules(), [claim], {"p": D(12)}, D("22.09"), 2) == {"x": D("2.09")}
    assert allocate(rules(), [claim], {"p": D(12)}, D(20), 2) == {"x": 0}
    assert allocate(rules(), [Claim("x", "p", D(200))], {}, D(150), 2)["x"] == 60
    assert allocate(rules(), [Claim("x", "p", D(3))], {}, D(150), 2)["x"] == 0


def test_simultaneous_claims_share_the_floor_and_related_limit_in_any_order() -> None:
    claims = [
        Claim("first", "related", D(100)),
        Claim("second", "related", D(100)),
        Claim("third", "other", D(60)),
    ]
    for order in permutations(claims):
        # 60 of group capacity left, 40 from the other group. 50 free for this wave.
        assert allocate(rules(), order, {"related": D(30)}, D(70), 0) == {
            "first": 15,
            "second": 15,
            "third": 20,
        }


def test_only_later_receipts_rebuild_an_exhausted_balance() -> None:
    assert missing_collateral([D(100), D(-60), D(15)]) == 45
    assert missing_collateral([D(-60), D(80), D(-30)]) == 30
    assert missing_collateral([D(-12), D(12)]) == 0


def test_reject_duplicate_risks_and_bad_insurance_limits() -> None:
    claim = Claim("x", "p", D(40))
    with pytest.raises(DomainError):
        allocate(rules(), [claim, claim], {}, D(40), 0)
    with pytest.raises(DomainError):
        allocate(rules(), [claim], {}, D("40.1"), 0)
    with pytest.raises(DomainError):
        allocate(rules(), [Claim("x", "p", D(40), D(41))], {}, D(100), 2)
    for bad in ({"share_bps": 10001}, {"share_bps": True}, {"floor": 150}, {"group_limit": 50}):
        with pytest.raises(ValidationError):
            InsuranceRules.model_validate({**rules().model_dump(), **bad})


def test_linked_losses_run_for_ten_years_on_identical_tapes_and_real_balances() -> None:
    from cooperative_clearing.modules.clearing.stress.insurance import Experiment, simulate

    draft = Experiment(months=120, seed=42)
    report = simulate(draft)
    assert report == simulate(draft)
    assert len(report.timeline) == 120
    assert len(report.comparisons) == 4
    before, insured, restored, both = report.comparisons
    assert len({r.loss for r in report.comparisons}) == 1
    assert before.indemnity == restored.indemnity == 0
    assert before.rebuilt == insured.rebuilt == 0
    assert restored.personal > before.personal
    assert insured.indemnity and insured.short_months and insured.uncovered > 0
    assert both.uncovered < min(insured.uncovered, restored.uncovered)
    assert both.cases > simulate(Experiment(months=120, linked=False)).comparisons[-1].cases
    assert both.uncovered == sum(m.uncovered - m.prior_paid for m in report.timeline)
    assert both.rebuilt == sum(m.rebuilt for m in report.timeline)
    balance, depleted = draft.initial, 0
    for m in report.timeline:
        balance += m.premium - m.indemnity
        depleted += m.personal - m.rebuilt
        assert m.indemnity <= m.requested
        assert m.loss == m.personal + m.indemnity - m.prior_paid + m.uncovered
        assert m.depleted == depleted >= 0
        assert draft.rules.floor <= balance == m.balance <= draft.rules.target
    assert both.ending_balance == balance
    assert both.depleted == depleted
    assert report.timeline[-1].cases == 0


def test_no_income_never_restores_a_source_and_no_false_recovery_date() -> None:
    from cooperative_clearing.modules.clearing.stress.insurance import Experiment, simulate

    report = simulate(Experiment(months=24, initial=0, premium=0, refill=0))
    assert all(r.indemnity == r.premium == r.rebuilt == 0 for r in report.comparisons)
    assert report.comparisons[-1].recovery_month is None
    assert len({r.uncovered for r in report.comparisons}) == 1
    for invalid in ({"months": 11}, {"months": 121}, {"initial": 1_000_000}, {"premium": -1}):
        with pytest.raises(ValidationError):
            Experiment.model_validate(invalid)


def test_offline_insurance_option_includes_all_series_without_changing_base_results(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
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
            "--insurance",
            "--insurance-months",
            "72",
            "--seed",
            "90",
        ],
    )
    main()
    report = json.loads(capsys.readouterr().out)
    assert report["insurance"]["experiment"]["seed"] == 90
    assert len(report["insurance"]["timeline"]) == 72
    assert len(report["insurance"]["comparisons"]) == 4
    monkeypatch.setattr(sys, "argv", ["coopctl", "stress-clearing", "--insurance-months", "121"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_eligible_old_claims_compete_after_refill_without_recreating_the_deductible() -> None:
    from cooperative_clearing.modules.clearing.stress.insurance import Experiment, simulate

    merged = simulate(Experiment(seed=42, months=60, carry_claims=True))
    once = simulate(Experiment(seed=42, months=60, carry_claims=False))
    live = merged.comparisons[-1]
    assert live.loss == once.comparisons[-1].loss
    assert live.uncovered < once.comparisons[-1].uncovered
    assert live.prior_paid > 0 and once.comparisons[-1].prior_paid == 0
    assert any(m.cases == 0 and m.prior_paid for m in merged.timeline)
    running = 0
    for row in merged.timeline:
        running += row.loss - row.personal - row.indemnity
        assert running == row.cumulative_gap >= row.outstanding >= 0
        assert row.outstanding == row.requested - row.indemnity
        assert row.uncovered == row.loss - row.personal - row.indemnity + row.prior_paid
    assert live.uncovered == running
    assert live.outstanding == merged.timeline[-1].outstanding


def test_a_reserved_claim_keeps_its_original_terms_across_policy_rotation() -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from cooperative_clearing.modules.risk.application.reserve_book import (
        ReserveBook,
        ReserveEntry,
        ReserveTerms,
    )

    rule_id = uuid4()
    old_policy, replacement = uuid4(), uuid4()
    approved = ReserveTerms(
        operation="RULES",
        policy_id=old_policy,
        policy_hash="v1",
        rule_id=None,
        insurance_rules=rules(),
    )

    entry = ReserveEntry(
        id=rule_id,
        proposed_at=datetime.now(UTC),
        proposer_id=uuid4(),
        proposal_hash="rule",
        evidence_id=uuid4(),
        proof_hash="proof",
        terms=approved,
        status="APPROVED",
    )
    book = ReserveBook(entries={rule_id: entry})
    book.apply(entry, replacement)
    assert book.insurance_rules is None
    assert book.held_insurance_rules(rule_id) == rules()
    with pytest.raises(DomainError):
        book.held_insurance_rules(uuid4())
