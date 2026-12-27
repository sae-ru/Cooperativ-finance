"""Private liquidity budgets, pinned by the terms of a two-person risk decision."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.payment_calendar import payment_calendar
from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.exchange.application.workout_read import conditional_limits
from cooperative_clearing.modules.identity.infrastructure.models import Member, Membership
from cooperative_clearing.modules.inventory.domain.types import ensure_unit_scale
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.risk.domain.liquidity import (
    VERSION,
    LiquidityLine,
    liquidity_lines,
)
from cooperative_clearing.modules.risk.domain.types import exact_amount, risk_error
from cooperative_clearing.modules.risk.infrastructure.models import RiskPolicy


@dataclass(frozen=True)
class LiquidityDraft:
    horizon_days: int
    weight_bps: int
    valid_until: datetime
    budgets: dict[UUID, Decimal]
    workout_bps: int = 0

    def payload(self) -> dict[str, object]:
        if (
            not 1 <= self.horizon_days <= 90
            or not 1 <= self.weight_bps <= 10000
            or self.valid_until.utcoffset() is None
            or not 0 <= self.workout_bps < 10000
            or not self.budgets
        ):
            raise risk_error("LIQUIDITY_INVALID")
        return {
            "version": VERSION,
            **({"workout_bps": self.workout_bps} if self.workout_bps else {}),
            "horizon_days": self.horizon_days,
            "weight_bps": self.weight_bps,
            "valid_until": self.valid_until.astimezone(UTC).isoformat(),
            "budgets": {
                str(k): format(exact_amount(v, allow_zero=True), "f")
                for k, v in self.budgets.items()
            },
        }


@dataclass(frozen=True, slots=True)
class LiquidityReport:
    policy_id: UUID
    unit: str
    scale: int
    as_of: datetime
    valid_until: datetime | None
    horizon_days: int
    weight_bps: int
    held: Decimal
    unconfirmed: Decimal
    members: list[LiquidityLine]
    workout_bps: int = 0


async def active_members(session: AsyncSession, coop: UUID) -> set[UUID]:
    return set(
        await session.scalars(
            select(Membership.member_id)
            .join(Member, Member.id == Membership.member_id)
            .where(
                Membership.cooperative_id == coop,
                Membership.status == "ACTIVE",
                Member.status == "ACTIVE",
            )
        )
    )


async def valuation(session: AsyncSession, coop: UUID, code: str) -> UnitOfMeasure:
    unit = await session.scalar(
        select(UnitOfMeasure).where(
            UnitOfMeasure.cooperative_id == coop,
            UnitOfMeasure.code == code,
            UnitOfMeasure.status == "ACTIVE",
            UnitOfMeasure.dimension == "VALUATION",
        )
    )
    if unit is None:
        raise risk_error("TRADE_UNIT_INVALID", 409)
    return unit


async def validate_draft(
    session: AsyncSession, coop: UUID, unit: UnitOfMeasure, draft: LiquidityDraft, ceiling: Decimal
) -> None:
    if draft.valid_until <= datetime.now(UTC):
        raise risk_error("LIQUIDITY_EXPIRED", 409)
    if not draft.budgets.keys() <= await active_members(session, coop):
        raise risk_error("LIQUIDITY_MEMBER_INVALID")
    ensure_unit_scale(ceiling, unit.decimal_scale)
    for value in draft.budgets.values():
        ensure_unit_scale(value, unit.decimal_scale)
        if value > ceiling:
            raise risk_error("LIQUIDITY_INVALID")


async def prepare_plan(
    session: AsyncSession,
    coop: UUID,
    code: str,
    draft: LiquidityDraft,
    limits: dict[str, Decimal] | None,
) -> tuple[dict[str, object], dict[str, object]]:
    if limits is None:
        raise risk_error("LIQUIDITY_INVALID")
    unit = await valuation(session, coop, code)
    await validate_draft(session, coop, unit, draft, limits["debt"])
    terms = draft.payload()
    private = {"budgets": terms.pop("budgets"), "nonce": str(uuid4())}
    terms.update(
        {"plan_hash": payload_hash(private), "unit_id": str(unit.id), "scale": unit.decimal_scale}
    )
    return terms, private


def read_plan(policy: RiskPolicy, unit: UnitOfMeasure) -> LiquidityDraft:
    terms = policy.terms_payload.get("liquidity")
    plan = policy.liquidity_plan
    if (
        not isinstance(terms, dict)
        or not isinstance(plan, dict)
        or payload_hash(policy.terms_payload) != policy.terms_hash
        or payload_hash(plan) != terms.get("plan_hash")
        or terms.get("unit_id") != str(unit.id)
        or terms.get("scale") != unit.decimal_scale
        or terms.get("version") != VERSION
    ):
        raise risk_error("LIQUIDITY_INCONSISTENT", 409)
    amounts = plan["budgets"]
    if not isinstance(amounts, dict):
        raise risk_error("LIQUIDITY_INCONSISTENT", 409)
    return LiquidityDraft(
        terms["horizon_days"],
        terms["weight_bps"],
        datetime.fromisoformat(terms["valid_until"]),
        {UUID(m): Decimal(v) for m, v in amounts.items()},
        terms.get("workout_bps", 0),
    )


async def assess(
    session: AsyncSession,
    policy: RiskPolicy,
    gross: dict[UUID, Decimal],
    debt_limit: Decimal,
    *,
    simulation: tuple[int, int, Decimal | None] | None = None,
    proposed: tuple[Payment, ...] = (),
) -> tuple[LiquidityReport, list[Payment]]:
    unit = await valuation(session, policy.cooperative_id, policy.denomination)
    bps = 0
    if simulation is not None:
        horizon, weight, amount = simulation
        budget = debt_limit if amount is None else amount
        if not budget.is_finite() or not 0 <= budget <= debt_limit:
            raise risk_error("LIQUIDITY_INVALID")
        ensure_unit_scale(budget, unit.decimal_scale)
        budgets = dict.fromkeys(gross, budget)
        until = None
    else:
        rule = read_plan(policy, unit)
        horizon, weight = rule.horizon_days, rule.weight_bps
        budgets = rule.budgets
        bps = rule.workout_bps
        until = rule.valid_until
    now = datetime.now(UTC)
    payments, held, unconfirmed = await payment_calendar(session, unit, now, horizon)
    lines = liquidity_lines(
        payments,
        {str(m): v for m, v in gross.items()},
        {str(m): v for m, v in budgets.items()},
        debt_limit=debt_limit,
        weight_bps=weight,
        scale=unit.decimal_scale,
        expired=until is not None and now >= until,
        workout_limits=await conditional_limits(
            session,
            unit,
            now,
            set(gross),
            payments,
            bps,
            await active_members(session, policy.cooperative_id) if bps else set(),
        ),
        proposed=tuple(
            replace(p, deadline=max(now.date(), p.deadline))
            for p in proposed
            if p.deadline <= now.date() + timedelta(days=horizon)
        ),
    )
    return LiquidityReport(
        policy.id,
        unit.code,
        unit.decimal_scale,
        now,
        until,
        horizon,
        weight,
        held,
        unconfirmed,
        lines,
        bps,
    ), payments
