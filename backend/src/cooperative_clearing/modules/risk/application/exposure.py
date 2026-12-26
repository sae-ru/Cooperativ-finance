"""Shared transaction boundary, related parties and unexecuted share reserves."""

from collections.abc import Sequence
from datetime import UTC
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.inventory.domain.types import decimal_text
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.risk.domain.types import (
    CommitmentStatus,
    RelatedLinkStatus,
    risk_error,
)
from cooperative_clearing.modules.risk.infrastructure.models import (
    ExposureCommitment,
    RelatedPartyLink,
)


async def active_reservations(
    session: AsyncSession, account_ids: Sequence[UUID]
) -> dict[UUID, Decimal]:
    if not account_ids:
        return {}
    rows = await session.execute(
        select(
            ExposureCommitment.account_id,
            func.sum(ExposureCommitment.amount_reserved - ExposureCommitment.executed_amount),
        )
        .where(
            ExposureCommitment.account_id.in_(account_ids),
            ExposureCommitment.status == CommitmentStatus.ACTIVE.value,
        )
        .group_by(ExposureCommitment.account_id)
    )
    return {key: Decimal(value) for key, value in rows}


async def related_group(session: AsyncSession, cooperative_id: UUID, member_id: UUID) -> set[UUID]:
    rows = list(
        (
            await session.execute(
                select(RelatedPartyLink.member_a_id, RelatedPartyLink.member_b_id).where(
                    RelatedPartyLink.cooperative_id == cooperative_id,
                    RelatedPartyLink.status == RelatedLinkStatus.ACTIVE.value,
                )
            )
        ).all()
    )
    edges: dict[UUID, set[UUID]] = {}
    for left, right in rows:
        edges.setdefault(left, set()).add(right)
        edges.setdefault(right, set()).add(left)
    seen = {member_id}
    pending = [member_id]
    while pending:
        current = pending.pop()
        for neighbor in edges.get(current, set()) - seen:
            seen.add(neighbor)
            pending.append(neighbor)
    return seen


async def lock_cooperative(session: AsyncSession, cooperative_id: UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"cooperative-clearing:risk:{cooperative_id}"},
    )


def check_commitment_terms(commitment: ExposureCommitment) -> None:
    expected = {
        "account_id": str(commitment.account_id),
        "policy_id": str(commitment.policy_id),
        "owner_member_id": str(commitment.owner_member_id),
        "commitment_type": commitment.commitment_type,
        "risk_type": commitment.risk_type,
        "risk_id": str(commitment.risk_id),
        "debtor_member_id": str(commitment.debtor_member_id)
        if commitment.debtor_member_id
        else None,
        "beneficiary_member_id": str(commitment.beneficiary_member_id)
        if commitment.beneficiary_member_id
        else None,
        "role_assignment_id": str(commitment.role_assignment_id)
        if commitment.role_assignment_id
        else None,
        "amount_reserved": decimal_text(commitment.amount_reserved),
        "max_loss": decimal_text(commitment.max_loss),
        "coverage_ratio": decimal_text(commitment.coverage_ratio),
        "starts_at": commitment.starts_at.astimezone(UTC).isoformat(),
        "expires_at": commitment.expires_at.astimezone(UTC).isoformat(),
        "release_condition": commitment.release_condition,
        "trigger_conditions": commitment.trigger_conditions,
        "exclusions": commitment.exclusions,
    }
    if payload_hash(commitment.terms_payload) != commitment.terms_hash or any(
        commitment.terms_payload.get(key) != value for key, value in expected.items()
    ):
        raise risk_error("COMMITMENT_TERMS_HASH_MISMATCH", 409)
