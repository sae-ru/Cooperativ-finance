"""Advisory plan using the same private, signed budget as trade admission."""

from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.exchange.infrastructure.models import Fulfillment, Obligation
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.risk.application.reserve_book import ReserveBook, read_book
from cooperative_clearing.modules.risk.application.trade import review_calendar
from cooperative_clearing.modules.risk.domain.cash_forecast import (
    CashProjection,
    FundingForecast,
    MemberProjection,
    forecast_cash,
)
from cooperative_clearing.modules.risk.domain.insurance import Claim, InsuranceRules, units
from cooperative_clearing.modules.risk.domain.premiums import (
    Contributor,
    FundingPlan,
    assess_funding,
)
from cooperative_clearing.modules.risk.domain.reserve import ZERO
from cooperative_clearing.modules.risk.domain.types import risk_error
from cooperative_clearing.modules.risk.infrastructure.models import ShareAccount, ShareContribution

if TYPE_CHECKING:
    from cooperative_clearing.modules.risk.application.reserve import Pool


class ForecastOrder(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    member_id: UUID
    day: date
    amount: Decimal = Field(gt=0, max_digits=38, decimal_places=12)


class ForecastRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orders: list[ForecastOrder] = Field(min_length=1, max_length=100)


def _committed(pool: "Pool", book: ReserveBook, start: int) -> tuple[dict[str, Decimal], Decimal]:
    """Pending proposals consume room but never count as confirmed cash."""
    used: dict[str, Decimal] = defaultdict(Decimal)
    pending = ZERO
    for entry in book.entries.values():
        terms = entry.terms
        if terms.operation != "FUND":
            continue
        if entry.status == "PENDING" and (
            terms.policy_id == pool.policy.id and terms.rule_id == book.rule_id
        ):
            pending += terms.amount
        elif book.approval_sequence.get(entry.id, 0) <= start:
            continue
        used[str(terms.member_id)] += terms.amount
    return used, pending


async def _other_deposits(session: AsyncSession, pool: "Pool", start: int) -> dict[str, Decimal]:
    policy = pool.policy
    reserve = await read_book(session, policy.cooperative_id, pool.unit.id, policy.id)
    used, _ = _committed(pool, reserve, start)
    deposits = await session.execute(
        select(ShareAccount.member_id, func.sum(ShareContribution.amount))
        .join(ShareContribution, ShareContribution.account_id == ShareAccount.id)
        .join(SignedEvent, SignedEvent.event_id == ShareContribution.event_id)
        .where(
            ShareAccount.cooperative_id == policy.cooperative_id,
            ShareAccount.denomination == pool.unit.code,
            SignedEvent.local_sequence > start,
        )
        .group_by(ShareAccount.member_id)
    )
    for member, amount in deposits:
        used[str(member)] = used.get(str(member), ZERO) + amount
    # An accepted cash fulfillment reduces outstanding principal. It must also
    # consume the original budget. Clearing without a cash transfer is excluded.
    payments = await session.execute(
        select(Obligation.debtor_member_id, func.sum(Fulfillment.accepted_quantity))
        .join(Fulfillment, Fulfillment.obligation_id == Obligation.id)
        .join(SignedEvent, SignedEvent.event_id == Fulfillment.accepted_event_id)
        .where(
            Obligation.cooperative_id == policy.cooperative_id,
            Obligation.unit_id == pool.unit.id,
            Fulfillment.accepted_quantity > 0,
            SignedEvent.local_sequence > start,
        )
        .group_by(Obligation.debtor_member_id)
    )
    for member, amount in payments:
        used[str(member)] = used.get(str(member), ZERO) + amount
    return used


async def funding_plan(
    session: AsyncSession,
    pool: "Pool",
    rules: InsuranceRules,
    claims: list[Claim],
    spent: dict[str, Decimal],
    deferred: int,
    orders: tuple[ForecastOrder, ...],
) -> FundingPlan:
    policy = pool.policy
    book = pool.book
    scale = pool.unit.decimal_scale
    start = await session.scalar(
        select(SignedEvent.local_sequence).where(SignedEvent.event_id == policy.proposed_event_id)
    )
    if start is None:
        raise risk_error("LIQUIDITY_INCONSISTENT", 409)
    committed, pending = _committed(pool, book, start)

    def distribute(people: list[Contributor]) -> FundingPlan:
        return assess_funding(
            rules,
            scale,
            book.balance,
            book.held,
            people,
            claims,
            spent,
            pending=pending,
            deferred=deferred,
        )

    if "liquidity" not in policy.terms_payload:
        if orders:
            raise risk_error("LIQUIDITY_INVALID", 409)
        return distribute(
            [
                Contributor(
                    k, pool.group(k), ZERO, committed=committed.get(k, ZERO), blocked="NO_PLAN"
                )
                for k in pool.active
            ]
        )

    liquidity, payments = await review_calendar(session, policy)
    if liquidity.valid_until is None:
        raise risk_error("LIQUIDITY_INCONSISTENT", 409)
    today = liquidity.as_of.date()
    through = today + timedelta(days=liquidity.horizon_days)
    planned: dict[str, dict[date, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    assigned = {line.member_id for line in liquidity.members if line.budget is not None}
    for order in orders:
        if str(order.member_id) not in assigned or not today <= order.day <= through:
            raise risk_error("LIQUIDITY_INVALID")
        units(order.amount, scale)
        planned[str(order.member_id)][order.day] += order.amount
    calendar: dict[str, list[Payment]] = defaultdict(list)
    for transfer in payments:
        calendar[transfer.payer].append(transfer)
        calendar[transfer.recipient].append(transfer)
    reserve_bps = rules.reserve_bps if rules.reserve_bps is not None else 2500
    projections: dict[str, CashProjection] = {}
    people: list[Contributor] = []
    protected: list[Contributor] = []
    other = await _other_deposits(session, pool, start)
    for line in liquidity.members:
        key = line.member_id
        # Never finance a contribution with a promised receipt. Deduct other
        # deposits since the budget snapshot, even across a change of rules.
        spare = min(line.available, (line.budget or ZERO) - line.gross - line.deduction)
        spare = max(ZERO, spare - other.get(key, ZERO))
        spare = spare.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_FLOOR)
        blocked = line.reason if line.reason != "OPEN" else None
        people.append(
            Contributor(
                key,
                pool.group(key),
                spare,
                min(line.gross, rules.claim_limit),
                min(line.impact, rules.claim_limit),
                committed.get(key, ZERO),
                blocked,
            )
        )
        if line.budget is None:
            protected.append(people[-1])
            continue
        # Gross already contains the dated payments. Restore just those to
        # opening cash before replay, leaving all other commitments encumbered.
        opening = (
            line.budget
            - line.deduction
            - other.get(key, ZERO)
            - committed.get(key, ZERO)
            - (line.gross - line.due)
        )
        flow = forecast_cash(
            key, today, opening, calendar[key], planned[key], pool.groups, reserve_bps, scale
        )
        projections[key] = flow
        protected.append(replace(people[-1], spare=max(ZERO, spare - flow.planned - flow.reserve)))

    prior = distribute(people)
    updated = distribute(protected)
    lines = [
        MemberProjection(
            new.member_id,
            projections[new.member_id],
            old.amount,
            new.amount,
            projections[new.member_id].stressed_low - new.amount,
        )
        for old, new in zip(prior.members, updated.members, strict=True)
        if new.member_id in projections
    ]
    forecast = FundingForecast(
        today, through, liquidity.valid_until, reserve_bps, prior.proposed, lines
    )
    return replace(updated, forecast=forecast)
