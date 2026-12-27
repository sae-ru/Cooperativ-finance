"""Common deadline schedule for control and credit decisions."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.recognition import marketplace_bases
from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.clearing.domain.engine import CALCULATION_PRECISION
from cooperative_clearing.modules.exchange.infrastructure.models import (
    Obligation,
    ObligationDispute,
)
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure


async def payment_calendar(
    session: AsyncSession,
    unit: UnitOfMeasure,
    now: datetime,
    horizon_days: int,
    *,
    lock: bool = False,
    original_dates: bool = False,
    obligation_id: UUID | None = None,
) -> tuple[list[Payment], Decimal, Decimal]:
    """Recognized cash flows for one valuation unit, independent of future netting."""
    today = now.date()
    through = today + timedelta(days=horizon_days)
    until = datetime.combine(through + timedelta(days=1), datetime.min.time(), UTC)
    # Direct payments include non-nettable debt, even where exclusion_reason
    # gives priority to CLEARING_NOT_ALLOWED over a concurrent dispute.
    disputed = (
        select(ObligationDispute.id)
        .where(
            ObligationDispute.obligation_id == Obligation.id,
            ObligationDispute.status == "OPEN",
        )
        .exists()
    )
    query = (
        select(Obligation, disputed)
        .where(
            Obligation.cooperative_id == unit.cooperative_id,
            Obligation.unit_id == unit.id,
            Obligation.status.in_(
                ("ACTIVE", "PARTIALLY_FULFILLED", "OVERDUE", "DISPUTED", "DEFAULTED")
            ),
            Obligation.created_at < now,
            Obligation.due_at < until,
            Obligation.quantity_total > Obligation.quantity_fulfilled + Obligation.quantity_cleared,
        )
        .order_by(Obligation.id)
    )
    if obligation_id is not None:
        query = query.where(Obligation.id == obligation_id)
    if lock:
        query = query.with_for_update(of=Obligation)
    rows = (await session.execute(query)).all()
    bases = await marketplace_bases(session, [item for item, _ in rows], unit.code, now)
    payments = []
    held = unconfirmed = Decimal(0)
    with localcontext(prec=CALCULATION_PRECISION):
        for item, has_dispute in rows:
            remaining = item.quantity_total - item.quantity_fulfilled - item.quantity_cleared
            amount = remaining
            if item.id in bases:
                basis, reason = bases[item.id]
                amount = basis.balance(unit.decimal_scale) if basis else Decimal(0)
                unconfirmed += remaining - amount
                if reason:
                    held += amount
                    continue
            if has_dispute or item.status == "DISPUTED" or item.quantity_submitted > 0:
                held += amount
            elif amount > 0:
                due = item.due_at.astimezone(UTC)
                payments.append(
                    Payment(
                        str(item.id),
                        str(item.debtor_member_id),
                        str(item.creditor_member_id),
                        due.date() if original_dates else max(today, due.date()),
                        amount,
                        due < now or item.status in {"OVERDUE", "DEFAULTED"},
                        partial_allowed=item.partial_allowed,
                    )
                )

    return payments, held, unconfirmed
