"""Read the complete incident, including holds, before assigning any individual loss."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.risk.application.exposure import check_commitment_terms
from cooperative_clearing.modules.risk.domain.loss_coverage import (
    CoveragePlan,
    Layer,
    LossSource,
    Order,
    compare_coverage,
)
from cooperative_clearing.modules.risk.domain.types import (
    CommitmentType,
    FaultClass,
    ShareContour,
    ensure_contour_supports,
    exact_amount,
    risk_error,
)
from cooperative_clearing.modules.risk.infrastructure.models import (
    CompensationTransfer,
    ExposureCommitment,
    LiabilityCase,
    ShareAccount,
)
from cooperative_clearing.modules.trust.infrastructure.models import (
    Appeal,
    ArbitrationDecision,
    TrustCase,
)

REVIEW = "COMPENSATION_SHARED_LOSS_REVIEW_REQUIRED"
Amount = Annotated[Decimal, Field(ge=0, max_digits=38, decimal_places=12)]


class LossStressRequest(BaseModel):
    """Amounts are hypothetical signed limits, never account or member identifiers."""

    model_config = ConfigDict(extra="forbid")

    loss: Amount
    returned: Amount
    role: Amount
    role_loss: Amount | None
    debtor: Amount
    sureties: list[Amount] = Field(max_length=32)
    fault: FaultClass
    appeal_pending: bool = False
    scale: int = Field(default=2, ge=0, le=12)

    def compare(self) -> CoveragePlan:
        sources = [
            LossSource(
                "role",
                Layer.ROLE,
                self.role,
                fault=self.fault,
                role_loss=self.role_loss,
                final=not self.appeal_pending,
            ),
            LossSource("debtor", Layer.DEBTOR, self.debtor, fault=self.fault),
            *(
                LossSource(f"surety-{i:02}", Layer.SURETY, cap, fault=self.fault)
                for i, cap in enumerate(self.sureties, 1)
            ),
        ]
        return compare_coverage(self.loss, sources, returned=self.returned, scale=self.scale)


@dataclass(frozen=True, slots=True)
class CoverageBook:
    denomination: str
    plan: CoveragePlan
    settled: dict[str, Decimal]
    pending: dict[str, Decimal]
    available: dict[str, Decimal]
    decisions: dict[str, UUID]

    def require(
        self, case_id: UUID, decision_id: UUID, amount: Decimal, *, accepting: bool = False
    ) -> None:
        key = str(case_id)
        if self.decisions.get(key) != decision_id:
            raise risk_error(REVIEW, 409)
        if accepting:
            if self.pending.get(key) != amount:
                raise risk_error(REVIEW, 409)
            return
        if key not in self.available:
            raise risk_error("COMPENSATION_PRIORITY_REQUIRED", 409)
        # A settled transfer closes its case. A token payment must not retire a senior layer.
        if amount > self.available[key] or (
            len(self.plan.layers) > 1 and amount != self.available[key]
        ):
            raise risk_error("COMPENSATION_ALLOCATION_MISMATCH", 409)


def role_bound(assignment_id: UUID | None, findings: Mapping[str, object]) -> Decimal | None:
    """Only the final panel may attribute a specific amount to this assignment."""
    if assignment_id is None or "role_loss" not in findings:
        return None
    value = findings["role_loss"]
    if (
        findings.get("role_assignment_id") != str(assignment_id)
        or not isinstance(value, str)
        or not re.fullmatch(r"[0-9]{1,26}(?:\.[0-9]{1,12})?", value)
    ):
        raise risk_error(REVIEW, 409)
    return exact_amount(Decimal(value), allow_zero=True)


def _source(
    case: LiabilityCase,
    bond: ExposureCommitment,
    account: ShareAccount,
    decision: ArbitrationDecision,
    transfer: CompensationTransfer | None,
    at: datetime,
    *,
    shared: bool,
    role_loss: Decimal | None,
) -> LossSource:
    check_commitment_terms(bond)
    kind = CommitmentType(bond.commitment_type)
    ensure_contour_supports(ShareContour(account.contour), kind)
    layer = {
        CommitmentType.ROLE_BOND: Layer.ROLE,
        CommitmentType.GUARANTEE: Layer.SURETY,
        CommitmentType.CREDIT_LIMIT: Layer.DEBTOR,
        CommitmentType.DIRECT_OBLIGATION: Layer.DEBTOR,
    }[kind]
    version = bond.terms_payload.get("coverage_rule")
    if version != Order.ROLE_FIRST and (version is not None or shared or layer == Layer.ROLE):
        raise risk_error(REVIEW, 409)
    if (
        account.cooperative_id != case.cooperative_id
        or bond.cooperative_id != case.cooperative_id
        or account.member_id != case.responsible_member_id
        or bond.owner_member_id != account.member_id
        or bond.accepted_event_id is None
        or bond.accepted_at is None
        or bond.accepted_at > at
        or bond.executed_amount != (transfer.amount if transfer else 0)
    ):
        raise risk_error(REVIEW, 409)
    cap = min(
        case.assessed_loss or Decimal(0), case.affected_amount, bond.max_loss, bond.amount_reserved
    )
    if not transfer:
        if bond.status != "ACTIVE" or not bond.starts_at <= at < bond.expires_at:
            cap = Decimal(0)
        elif account.status != "ACTIVE":
            raise risk_error(REVIEW, 409)
    # A single source may settle for less. Its closed case cannot fund the difference.
    if transfer and not shared:
        cap = min(cap, transfer.amount)
    if decision.fault_class is None:
        cap = Decimal(0)
    return LossSource(
        key=str(case.id),
        layer=layer,
        capacity=cap,
        ratio=bond.coverage_ratio if version else Decimal(1),
        fault=FaultClass(decision.fault_class or FaultClass.FORCE_MAJEURE),
        role_loss=role_loss,
    )


async def decision_loss(
    session: AsyncSession,
    liability: LiabilityCase,
    trust_case: TrustCase,
    decision: ArbitrationDecision,
    *,
    include_rejected: bool = False,
) -> Decimal:
    if (
        trust_case.id != decision.case_id
        or trust_case.cooperative_id != liability.cooperative_id
        or trust_case.source_type != "LIABILITY"
        or trust_case.source_reference != str(liability.id)
        or trust_case.subject_member_id != liability.responsible_member_id
        or liability.assessed_event_id is None
        or str(liability.assessed_event_id) not in trust_case.source_event_ids
    ):
        raise risk_error("COMPENSATION_DECISION_SOURCE_MISMATCH", 409)
    now = datetime.now(UTC)
    if decision.stage == "ORIGINAL":
        appeal = await session.scalar(select(Appeal.id).where(Appeal.case_id == trust_case.id))
        if (
            trust_case.status != "DECIDED"
            or trust_case.appeal_until is None
            or trust_case.appeal_until > now
            or liability.appeal_until is None
            or liability.appeal_until > now
            or appeal is not None
        ):
            raise risk_error("COMPENSATION_DECISION_NOT_FINAL", 409)
        if include_rejected and decision.outcome == "UNSUBSTANTIATED":
            return Decimal(0)
        if decision.outcome not in {"SUBSTANTIATED", "PARTLY_SUBSTANTIATED"}:
            raise risk_error("COMPENSATION_DECISION_NOT_FINAL", 409)
    elif decision.stage == "APPEAL":
        appeal = await session.scalar(
            select(Appeal).where(
                Appeal.case_id == trust_case.id,
                Appeal.appeal_decision_id == decision.id,
                Appeal.status == "DECIDED",
            )
        )
        if trust_case.status != "CLOSED" or appeal is None:
            raise risk_error("COMPENSATION_DECISION_NOT_FINAL", 409)
        if include_rejected and decision.outcome == "OVERTURNED":
            return Decimal(0)
        if decision.outcome != "AFFIRMED":
            raise risk_error("COMPENSATION_DECISION_NOT_FINAL", 409)
    else:
        raise risk_error("COMPENSATION_DECISION_NOT_FINAL", 409)
    if decision.established_loss is None:
        raise risk_error("COMPENSATION_DECISION_LOSS_REQUIRED", 409)
    loss = exact_amount(decision.established_loss, allow_zero=True)
    if loss <= 0 and not include_rejected:
        raise risk_error("COMPENSATION_DECISION_LOSS_REQUIRED", 409)
    return loss


async def _attributed_loss(
    session: AsyncSession, bond: ExposureCommitment, verdict: ArbitrationDecision
) -> Decimal | None:
    if bond.commitment_type != CommitmentType.ROLE_BOND:
        return None
    named = role_bound(bond.role_assignment_id, verdict.causal_findings)
    if verdict.stage != "APPEAL":
        return named
    # Affirmation preserves the attribution of the original ruling, including no attribution.
    original = await session.scalar(
        select(ArbitrationDecision)
        .join(Appeal, Appeal.original_decision_id == ArbitrationDecision.id)
        .where(
            Appeal.appeal_decision_id == verdict.id,
            ArbitrationDecision.case_id == verdict.case_id,
            ArbitrationDecision.stage == "ORIGINAL",
        )
    )
    if original is None:
        raise risk_error(REVIEW, 409)
    prior = role_bound(bond.role_assignment_id, original.causal_findings)
    if named is not None and named != prior:
        raise risk_error(REVIEW, 409)
    return prior


async def coverage_book(session: AsyncSession, anchor: LiabilityCase) -> CoverageBook:
    """Use a read snapshot for previews or the cooperative lock for money commands."""
    chosen = await session.get(ExposureCommitment, anchor.commitment_id)
    if chosen is None:
        raise risk_error(REVIEW, 409)
    rows = (
        await session.execute(
            select(LiabilityCase, ExposureCommitment, ShareAccount)
            .join(ExposureCommitment, ExposureCommitment.id == LiabilityCase.commitment_id)
            .join(ShareAccount, ShareAccount.id == ExposureCommitment.account_id)
            .where(
                ExposureCommitment.cooperative_id == anchor.cooperative_id,
                ExposureCommitment.risk_id == chosen.risk_id,
            )
            .order_by(LiabilityCase.id)
        )
    ).all()
    if not rows or len({bond.id for _, bond, _ in rows}) != len(rows):
        raise risk_error(REVIEW, 409)
    # An incident_reference is unique per case. Signed risk_id links the distinct filings.
    if len({account.denomination for _, _, account in rows}) != 1:
        raise risk_error(REVIEW, 409)
    case_ids = [case.id for case, _, _ in rows]
    by_reference = {str(case.id): (case, bond) for case, bond, _ in rows}
    transfers = {
        t.liability_case_id: t
        for t in await session.scalars(
            select(CompensationTransfer).where(
                CompensationTransfer.liability_case_id.in_(case_ids),
                CompensationTransfer.status.in_(("PENDING_ACCEPTANCE", "SETTLED")),
            )
        )
    }
    # One current ruling per file. A remand invalidates an older positive decision.
    rulings: dict[str, tuple[TrustCase, ArbitrationDecision]] = {}
    for trust, decision in await session.execute(
        select(TrustCase, ArbitrationDecision)
        .outerjoin(ArbitrationDecision, ArbitrationDecision.case_id == TrustCase.id)
        .where(
            TrustCase.cooperative_id == anchor.cooperative_id,
            TrustCase.source_type == "LIABILITY",
            TrustCase.source_reference.in_([str(key) for key in case_ids]),
        )
        .order_by(ArbitrationDecision.decision_round.desc())
    ):
        key = trust.source_reference
        case, bond = by_reference[key]
        # A claimant can type a case number. Only its own assessment links a dispute.
        if (
            trust.subject_member_id != case.responsible_member_id
            or str(case.assessed_event_id) not in trust.source_event_ids
            or bond.beneficiary_member_id not in (None, trust.claimant_member_id)
        ):
            continue
        if decision is None:
            raise risk_error("COMPENSATION_DECISION_NOT_FINAL", 409)
        if key in rulings and rulings[key][0].id != trust.id:
            raise risk_error(REVIEW, 409)
        rulings.setdefault(key, (trust, decision))
    if len({t.claimant_member_id for t, _ in rulings.values()}) > 1:
        raise risk_error(REVIEW, 409)

    decisions: dict[str, UUID] = {}
    settled: dict[str, Decimal] = {}
    pending: dict[str, Decimal] = {}
    sources: list[LossSource] = []
    bounds: list[Decimal] = []
    now = datetime.now(UTC)
    unit = rows[0][2].denomination
    for case, bond, account in rows:
        key = str(case.id)
        if case.status == "OPEN" or case.assessed_loss is None or key not in rulings:
            raise risk_error("COMPENSATION_DECISION_NOT_FINAL", 409)
        trust, verdict = rulings[key]
        bound = await decision_loss(session, case, trust, verdict, include_rejected=True)
        transfer = transfers.get(case.id)
        if transfer:
            if (
                transfer.trust_decision_id != verdict.id
                or transfer.recipient_member_id != trust.claimant_member_id
                or transfer.commitment_id != bond.id
                or transfer.denomination != unit
            ):
                raise risk_error(REVIEW, 409)
            amounts = pending if transfer.status == "PENDING_ACCEPTANCE" else settled
            amounts[key] = transfer.amount
        decisions[key] = verdict.id
        source = _source(
            case,
            bond,
            account,
            verdict,
            transfer,
            now,
            shared=len(rows) > 1,
            role_loss=await _attributed_loss(session, bond, verdict) if bound else None,
        )
        if bound:
            bounds.append(bound)
            sources.append(source)
        elif transfer:
            raise risk_error(REVIEW, 409)
    plan = compare_coverage(min(bounds, default=Decimal(0)), sources)
    return CoverageBook(
        unit, plan, settled, pending, plan.next_amounts(settled, pending), decisions
    )
