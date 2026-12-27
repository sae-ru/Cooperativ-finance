"""Rebuild a bilateral plan from signed decisions and actual obligation balances."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.exchange.domain.types import exchange_error
from cooperative_clearing.modules.exchange.domain.workout import Progress, schedule
from cooperative_clearing.modules.exchange.infrastructure.models import Obligation
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent


@dataclass(frozen=True, slots=True)
class WorkoutView:
    status: str
    version: int
    remaining: Decimal
    can_propose: bool
    can_decide: bool
    proposal_hash: str | None = None
    start: date | None = None
    periods: int | None = None
    interval_days: int | None = None
    principal: Decimal | None = None
    progress: Progress | None = None


def balance(row: Obligation) -> Decimal:
    with localcontext(prec=80):
        return row.quantity_total - row.quantity_fulfilled - row.quantity_cleared


async def latest(session: AsyncSession, coop: UUID, ids: list[UUID]) -> dict[UUID, SignedEvent]:
    if not ids:
        return {}
    events = await session.scalars(
        select(SignedEvent)
        .where(
            SignedEvent.aggregate_type == "debt_workout",
            SignedEvent.aggregate_id.in_(ids),
            SignedEvent.actor_organization_id == coop,
        )
        .distinct(SignedEvent.aggregate_id)
        .order_by(SignedEvent.aggregate_id, SignedEvent.local_sequence.desc())
    )
    return {event.aggregate_id: event for event in events}


def describe(
    row: Obligation,
    unit: UnitOfMeasure,
    now: datetime,
    recognized: Decimal | None,
    event: SignedEvent | None,
    actor: UUID | None = None,
) -> WorkoutView:
    remaining = balance(row)
    eligible = (
        unit.dimension == "VALUATION"
        and unit.status == "ACTIVE"
        and row.status in {"ACTIVE", "PARTIALLY_FULFILLED", "OVERDUE"}
        and row.due_at < now
        and row.partial_allowed
        and row.debtor_member_id != row.creditor_member_id
        and recognized == remaining
        and remaining > 0
        and not row.quantity_submitted
    )
    sufficient = eligible and remaining >= Decimal(2).scaleb(-unit.decimal_scale)
    can_start = sufficient and actor == row.debtor_member_id
    if event is None:
        return WorkoutView(
            "AVAILABLE" if sufficient else "UNAVAILABLE", row.version, remaining, can_start, False
        )
    terms = event.payload["terms"]
    if (
        event.event_type not in {"obligations.workout_proposed", "obligations.workout_decided"}
        or not isinstance(terms, dict)
        or terms.get("method") != "CUMULATIVE_V1"
        or payload_hash(terms) != event.payload["proposal_hash"]
        or terms["obligation_id"] != str(row.id)
        or terms["unit_id"] != str(unit.id)
        or terms["scale"] != unit.decimal_scale
        or terms["debtor"] != str(row.debtor_member_id)
        or terms["creditor"] != str(row.creditor_member_id)
    ):
        raise exchange_error("WORKOUT_INCONSISTENT", 409)
    start = date.fromisoformat(terms["start"])
    count, interval = terms["periods"], terms["interval_days"]
    principal = Decimal(terms["principal"])
    pending = event.event_type == "obligations.workout_proposed"
    if event.actor_person_id != (row.debtor_member_id if pending else row.creditor_member_id):
        raise exchange_error("WORKOUT_INCONSISTENT", 409)
    if not pending and not isinstance(event.payload.get("approve"), bool):
        raise exchange_error("WORKOUT_INCONSISTENT", 409)
    if not pending and event.payload["approve"] is False:
        return WorkoutView("REJECTED", row.version, remaining, can_start, False)
    if pending and (
        row.version != terms["version"]
        or remaining != principal
        or now.date() >= start + timedelta(days=interval)
    ):
        return WorkoutView("STALE", row.version, remaining, can_start, False)
    plan = schedule(principal, remaining, unit.decimal_scale, start, count, interval, now.date())
    status = "PROPOSED" if pending else plan.status
    if remaining and not eligible:
        status = "SUSPENDED"
    return WorkoutView(
        status,
        row.version,
        remaining,
        False,
        bool(eligible and pending and actor == row.creditor_member_id),
        payload_hash(terms),
        start,
        count,
        interval,
        principal,
        plan,
    )


async def conditional_limits(
    session: AsyncSession,
    unit: UnitOfMeasure,
    now: datetime,
    members: set[UUID],
    payments: list[Payment],
    bps: int,
    active: set[UUID],
) -> dict[str, int]:
    """Any unrecognized, pending or unscheduled overdue balance vetoes the exception."""
    query = select(Obligation).where(
        Obligation.cooperative_id == unit.cooperative_id,
        Obligation.unit_id == unit.id,
        Obligation.debtor_member_id.in_(members),
        Obligation.status.in_(
            ("ACTIVE", "PARTIALLY_FULFILLED", "OVERDUE", "DISPUTED", "DEFAULTED")
        ),
        or_(Obligation.due_at < now, Obligation.status.in_(("OVERDUE", "DEFAULTED"))),
        Obligation.quantity_total > Obligation.quantity_fulfilled + Obligation.quantity_cleared,
    )
    if not bps:
        # A pending receipt leaves the cash forecast, but cannot reopen credit.
        debtors = await session.scalars(
            query.with_only_columns(Obligation.debtor_member_id).distinct()
        )
        return {str(m): 0 for m in debtors}
    rows = list(await session.scalars(query))
    decisions = await latest(session, unit.cooperative_id, [r.id for r in rows])
    recognized = {p.key: p.amount for p in payments if p.delayed}
    limits: dict[str, int] = {}
    for row in rows:
        member = str(row.debtor_member_id)
        view = describe(row, unit, now, recognized.get(str(row.id)), decisions.get(row.id))
        if (
            view.status != "ON_TRACK"
            or row.creditor_member_id not in active
            or row.debtor_member_id not in active
        ):
            limits[member] = 0
        else:
            limits.setdefault(member, bps)
    return limits
