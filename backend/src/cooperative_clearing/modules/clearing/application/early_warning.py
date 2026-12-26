"""Review payment dependencies in one cooperative and valuation unit."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.payment_calendar import payment_calendar
from cooperative_clearing.modules.clearing.application.service import ClearingService
from cooperative_clearing.modules.clearing.domain.early_warning import (
    WarningReport,
    trace_payments,
)
from cooperative_clearing.modules.clearing.domain.engine import (
    CALCULATION_PRECISION,
    clearing_error,
)
from cooperative_clearing.modules.clearing.infrastructure.models import ClearingPolicy
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure


@dataclass(frozen=True, slots=True)
class PaymentReview:
    policy_id: UUID
    cooperative_id: UUID
    unit: str
    as_of: datetime
    through: date
    buffer: Decimal
    held: Decimal
    unconfirmed: Decimal
    report: WarningReport


async def payment_review(
    session: AsyncSession,
    policy: ClearingPolicy,
    *,
    horizon_days: int,
    buffer: Decimal,
    stop_largest: bool,
    stop_member: UUID | None,
) -> PaymentReview:
    policy = await ClearingService._active_policy(session, policy.id)
    unit = await session.get(UnitOfMeasure, policy.valuation_unit_id)
    if (
        unit is None
        or unit.cooperative_id != policy.cooperative_id
        or unit.dimension != "VALUATION"
        or unit.status != "ACTIVE"
        or unit.decimal_scale != policy.decimal_scale
    ):
        raise clearing_error("VALUATION_UNIT_NOT_ELIGIBLE", 409)
    with localcontext(prec=CALCULATION_PRECISION):
        if not 0 <= horizon_days <= 90 or buffer % Decimal(1).scaleb(-unit.decimal_scale):
            raise clearing_error("PAYMENT_SCENARIO_INVALID")

    now = datetime.now(UTC)
    payments, held, unconfirmed = await payment_calendar(session, unit, now, horizon_days)
    through = now.date() + timedelta(days=horizon_days)
    return PaymentReview(
        policy.id,
        policy.cooperative_id,
        unit.code,
        now,
        through,
        buffer,
        held,
        unconfirmed,
        trace_payments(
            payments,
            buffer=buffer,
            stop_largest=stop_largest,
            stop_member=str(stop_member) if stop_member is not None else None,
        ),
    )
