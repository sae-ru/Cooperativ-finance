"""One external receipt cannot fund multiple ring-fenced accounts."""

from unicodedata import normalize
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.risk.application.reserve_book import AGGREGATE, INSURANCE
from cooperative_clearing.modules.risk.domain.types import risk_error


def payment_reference(reference: str, *, fund: bool = False) -> str:
    canonical = " ".join(normalize("NFKC", reference).casefold().split())
    if fund and len(canonical) < 3:
        raise risk_error("RESERVE_INVALID")
    if len(canonical) < 2:
        raise risk_error("SOURCE_REFERENCE_INVALID")
    return payload_hash({"payment_reference": canonical})


async def unique_movement(session: AsyncSession, coop: UUID, reference: str, proof: str) -> None:
    # Check all units under the same cooperative lock, including undecided receipts.
    if await session.scalar(
        select(SignedEvent.event_id).where(
            SignedEvent.actor_organization_id == coop,
            SignedEvent.event_type == "shares.contribution_recorded",
            or_(
                SignedEvent.payload["reference_hash"].astext == reference,
                SignedEvent.payload["receipt_hashes"].contains([proof]),
            ),
        )
    ):
        raise risk_error("RESERVE_DUPLICATE", 409)
    rows = await session.scalars(
        select(SignedEvent.aggregate_id).where(
            SignedEvent.actor_organization_id == coop,
            SignedEvent.aggregate_type.in_((AGGREGATE, INSURANCE)),
            SignedEvent.event_type == "risk.reserve_proposed",
            SignedEvent.payload["terms"]["operation"].astext.in_(("FUND", "PAY")),
            or_(
                SignedEvent.payload["terms"]["reference_hash"].astext == reference,
                SignedEvent.payload["proof_hash"].astext == proof,
            ),
        )
    )
    ids = set(rows)
    if ids:
        rejected = await session.scalars(
            select(SignedEvent.aggregate_id).where(
                SignedEvent.aggregate_type.in_((AGGREGATE, INSURANCE)),
                SignedEvent.aggregate_id.in_(ids),
                SignedEvent.event_type == "risk.reserve_decided",
                SignedEvent.payload["approve"].astext == "false",
            )
        )
        if ids - set(rejected):
            raise risk_error("RESERVE_DUPLICATE", 409)
