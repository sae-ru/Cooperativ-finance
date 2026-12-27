"""The debtor proposes a fixed horizon. Only the creditor may consent to its hash."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.payment_calendar import payment_calendar
from cooperative_clearing.modules.exchange.application.common import (
    ExchangeCommandResult,
    begin_exchange_command,
    complete_exchange_command,
    party_actor,
)
from cooperative_clearing.modules.exchange.application.service import ExchangeService
from cooperative_clearing.modules.exchange.application.workout_read import (
    WorkoutView,
    describe,
    latest,
)
from cooperative_clearing.modules.exchange.domain.types import exchange_error
from cooperative_clearing.modules.exchange.domain.workout import schedule
from cooperative_clearing.modules.exchange.infrastructure.models import Obligation
from cooperative_clearing.modules.identity.domain.types import Principal
from cooperative_clearing.modules.inventory.domain.types import decimal_text
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.domain.assurance import (
    CommandAssurance,
    ExposureCategory,
    ExposureClaim,
    ExposureEffect,
    actor_party,
    member_party,
)
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.risk.application.exposure import lock_cooperative
from cooperative_clearing.shared.core.config import Settings


async def _load(
    session: AsyncSession, principal: Principal, oid: UUID, *, lock: bool = False
) -> tuple[Obligation, UnitOfMeasure, SignedEvent | None, WorkoutView]:
    query = select(Obligation).where(
        Obligation.id == oid,
        or_(
            Obligation.debtor_member_id == principal.member_id,
            Obligation.creditor_member_id == principal.member_id,
        ),
    )
    if lock:
        coop = await session.scalar(query.with_only_columns(Obligation.cooperative_id))
        if coop is None:
            raise exchange_error("OBLIGATION_NOT_FOUND", 404)
        await lock_cooperative(session, coop)
        query = query.with_for_update()
    row = await session.scalar(query)
    if row is None or principal.member_id is None:
        raise exchange_error("OBLIGATION_NOT_FOUND", 404)
    party_actor(principal, row.cooperative_id, principal.member_id)
    unit = await session.get(UnitOfMeasure, row.unit_id)
    if unit is None or unit.cooperative_id != row.cooperative_id or unit.dimension != "VALUATION":
        raise exchange_error("WORKOUT_INVALID", 409)
    now = datetime.now(UTC)
    payments, _, _ = await payment_calendar(session, unit, now, 1, obligation_id=oid)
    last = (await latest(session, row.cooperative_id, [oid])).get(oid)
    amount = next((p.amount for p in payments if p.delayed), None)
    return row, unit, last, describe(row, unit, now, amount, last, principal.member_id)


async def workout_view(session: AsyncSession, principal: Principal, oid: UUID) -> WorkoutView:
    return (await _load(session, principal, oid))[3]


async def workout_command(
    session: AsyncSession,
    settings: Settings,
    principal: Principal,
    oid: UUID,
    idempotency_key: str,
    request_id: UUID | None,
    *,
    expected_version: int | None = None,
    periods: int | None = None,
    interval_days: int | None = None,
    proposal_hash: str | None = None,
    approve: bool | None = None,
) -> ExchangeCommandResult:
    record, replay = await begin_exchange_command(
        session,
        principal,
        "EXCHANGE_WORKOUT",
        idempotency_key,
        {
            "id": str(oid),
            "expected_version": expected_version,
            "periods": periods,
            "interval_days": interval_days,
            "proposal_hash": proposal_hash,
            "approve": approve,
        },
    )
    if replay:
        return replay
    row, unit, last, view = await _load(session, principal, oid, lock=True)
    coop = row.cooperative_id
    proposing = approve is None
    actor = party_actor(
        principal, coop, row.debtor_member_id if proposing else row.creditor_member_id
    )
    for member in (row.debtor_member_id, row.creditor_member_id):
        await ExchangeService._eligible_member(session, coop, member)
    evidence: list[object] = [{"event_id": str(row.last_event_id), "kind": "OBLIGATION_STATE"}]
    if proposing:
        if (
            not view.can_propose
            or expected_version != row.version
            or periods is None
            or interval_days is None
            or proposal_hash is not None
        ):
            raise exchange_error("WORKOUT_STALE", 409)
        today = datetime.now(UTC).date()
        schedule(
            view.remaining, view.remaining, unit.decimal_scale, today, periods, interval_days, today
        )
        terms = {
            "id": str(uuid4()),
            "method": "CUMULATIVE_V1",
            "obligation_id": str(oid),
            "version": row.version,
            "debtor": str(row.debtor_member_id),
            "creditor": str(row.creditor_member_id),
            "unit_id": str(unit.id),
            "scale": unit.decimal_scale,
            "start": today.isoformat(),
            "principal": decimal_text(view.remaining),
            "periods": periods,
            "interval_days": interval_days,
        }
        effect = ExposureEffect.REQUEST
    else:
        if (
            not view.can_decide
            or last is None
            or proposal_hash != view.proposal_hash
            or not isinstance(last.payload["terms"], dict)
        ):
            raise exchange_error("WORKOUT_STALE", 409)
        terms = last.payload["terms"]
        evidence.append({"event_id": str(last.event_id), "kind": "WORKOUT_PROPOSAL"})
        effect = ExposureEffect.APPROVE if approve else ExposureEffect.REJECT
    signed = payload_hash(terms)
    party = member_party(actor.person_id, actor.role_assignment_id)
    event = await ExchangeService(settings).journal.append(
        session,
        event_type="obligations.workout_proposed" if proposing else "obligations.workout_decided",
        aggregate_type="debt_workout",
        aggregate_id=oid,
        aggregate_version=last.aggregate_version + 1 if last else 1,
        actor=actor,
        payload={"terms": terms, "proposal_hash": signed, "approve": approve},
        assurance=CommandAssurance(
            on_behalf_of=actor_party(actor),
            exposure=ExposureClaim(
                category=ExposureCategory.OBLIGATION,
                effect=effect,
                subject_type="debt_workout",
                subject_id=oid,
                amount=view.remaining,
                unit=str(unit.id),
                basis_refs=(signed,),
            ),
            next_responsible=(
                member_party(row.creditor_member_id if proposing else row.debtor_member_id),
            ),
            attesters=(party,),
            approvers=() if proposing else (party,),
            evidence_refs=tuple(evidence),
        ),
    )
    await ExchangeService._audit(
        session,
        principal,
        coop,
        "EXCHANGE_WORKOUT_PROPOSE" if proposing else "EXCHANGE_WORKOUT_DECIDE",
        "debt_workout",
        oid,
        event.event_id,
        request_id,
    )
    return complete_exchange_command(record, event.event_id, oid)
