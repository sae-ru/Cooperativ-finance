"""Read-only planning of repeat purchases, material renewal and production funding."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from uuid import UUID

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.payment_calendar import payment_calendar
from cooperative_clearing.modules.inventory.domain.types import ensure_unit_scale
from cooperative_clearing.modules.risk.application.antifraud_enforcement import (
    require_antifraud_action_allowed,
)
from cooperative_clearing.modules.risk.application.demand import catalog, supply_charges
from cooperative_clearing.modules.risk.application.production import linked_materials
from cooperative_clearing.modules.risk.application.reserve import Pool
from cooperative_clearing.modules.risk.application.trade import Charge, preview_trade
from cooperative_clearing.modules.risk.domain.continuity import PathKey, path_key, reroute, routes
from cooperative_clearing.modules.risk.domain.cycle import (
    CYCLES,
    DAYS,
    Bid,
    CyclePeriod,
    CycleTerms,
    Failure,
    Market,
    Programme,
    evaluate,
)
from cooperative_clearing.modules.risk.domain.demand import MAX_ORDERS
from cooperative_clearing.modules.risk.domain.interruption import Interruption, Shock, disrupt
from cooperative_clearing.modules.risk.domain.outlook import (
    Forecast,
    Outlook,
    forecast,
    month_start,
)
from cooperative_clearing.modules.risk.domain.production import Amount, Input, Positive
from cooperative_clearing.modules.risk.domain.restart import Recovery, RestartReport, respond
from cooperative_clearing.modules.risk.domain.types import AntifraudSubjectType, risk_error
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.domain.errors import DomainError


class RepeatOrder(Input):
    buyer_id: UUID
    quantity: Positive
    budget: Amount


class CycleRequest(Input):
    start: date
    route: UUID
    bids: list[RepeatOrder] = Field(min_length=1, max_length=MAX_ORDERS)
    terms: CycleTerms
    lender_id: UUID | None = None
    cash: dict[UUID, Amount]
    shock: Shock | None = None
    recovery: Recovery | None = None
    outlook: Outlook | None = None


@dataclass(frozen=True, slots=True)
class CycleReport:
    as_of: datetime
    through: date
    valid_until: datetime
    unit: str
    product_unit: str
    baseline: list[Decimal]
    best: Programme | None
    checked: int
    blocked: dict[str, int]
    failed_limits: int
    example: Failure | None
    held: Decimal
    unconfirmed: Decimal
    interruption: Interruption | None = None
    restart: RestartReport | None = None
    outlook: Forecast | None = None
    outlook_held: Decimal | None = None
    outlook_unconfirmed: Decimal | None = None


def _production(period: CyclePeriod, seller: UUID) -> list[Charge]:
    local = period.local
    if not local:
        return []
    result = [
        Charge(
            UUID(s.payer),
            UUID(s.member_id),
            s.paid,
            datetime.combine(s.ordered, datetime.min.time(), UTC),
            False,
        )
        for s in local.steps
    ]
    result.extend(
        Charge(
            seller, UUID(k), v, datetime.combine(period.production, datetime.min.time(), UTC), False
        )
        for k, v in local.wages.items()
        if v
    )
    return result


async def plan_cycle(
    session: AsyncSession, settings: Settings, pool: Pool, payload: CycleRequest
) -> CycleReport:
    view, book = await catalog(session, settings, pool)
    supply = book.routes.get(payload.route)
    start = view.as_of.date()
    if not supply or start != payload.start or supply.route.dispatch < start:
        raise risk_error("DEMAND_STALE", 409)
    t = payload.terms
    coop = pool.policy.cooperative_id
    unit = pool.unit.decimal_scale
    scale = supply.offer.unit_scale
    route = supply.route
    horizon = CYCLES * DAYS - 1
    end = start + timedelta(days=horizon)
    actors = set(payload.cash) | {r.buyer_id for r in payload.bids}
    if payload.lender_id:
        actors.add(payload.lender_id)
    if not {str(m) for m in actors} <= pool.active:
        raise risk_error("CYCLE_INVALID")
    for amount in [*payload.cash.values(), t.own_limit, t.line_limit]:
        ensure_unit_scale(amount, unit)
    ensure_unit_scale(t.repeat_capacity, scale)
    policy, shock = payload.recovery, payload.shock
    if policy:
        if not shock or (not shock.material and policy.accepted_bps and not supply.offer.divisible):
            raise risk_error("RESTART_INVALID")
        ensure_unit_scale(policy.repair_cost, unit)
        if policy.immediate_cover and not (t.stages and t.stages.pledges):
            raise risk_error("STAGES_INVALID")
    elif shock and t.stages:
        raise risk_error("RESTART_INVALID")
    if t.stages and not t.stages.pledges.keys() <= pool.active:
        raise risk_error("STAGES_INVALID")
    continuity = policy.continuity if policy else None
    outlook = payload.outlook
    extended_end = month_start(start, outlook.months) - timedelta(days=1) if outlook else end
    plans = [plan for plan in (continuity, outlook) if plan is not None]
    linked = linked_materials(t.materials, view.materials)
    for scheme in plans:
        if not scheme.members() <= pool.active:
            raise risk_error("CONTINUITY_INVALID")
        for alt in scheme.alternatives:
            if alt.material in linked:
                for stage in alt.stages:
                    ensure_unit_scale(stage.capacity, linked[alt.material].scale)
    for code, lot in linked.items():
        if lot.expires_at and lot.expires_at.astimezone(UTC).date() <= extended_end:
            raise risk_error("PRODUCTION_STALE", 409)
        if code in t.restock:
            ensure_unit_scale(t.restock[code].limit, lot.scale)
    if (
        payload.shock
        and payload.shock.material
        and (not t.chain or payload.shock.material not in t.chain.sources)
    ):
        raise risk_error("CHAIN_INVALID")
    if t.chain:
        if not t.chain.members() <= pool.active:
            raise risk_error("CHAIN_INVALID")
        for code, path in t.chain.sources.items():
            if code in linked:
                for stage in path:
                    ensure_unit_scale(stage.capacity, linked[code].scale)
    subjects = [
        (AntifraudSubjectType.MEMBER, route.seller_id),
        (AntifraudSubjectType.MEMBER, supply.carrier),
    ]
    if t.chain:
        subjects.extend(
            (AntifraudSubjectType.MEMBER, UUID(key)) for key in sorted(t.chain.members())
        )
    if t.stages:
        subjects.extend(
            (AntifraudSubjectType.MEMBER, UUID(key)) for key in sorted(t.stages.pledges)
        )
    for scheme in plans:
        subjects.extend((AntifraudSubjectType.MEMBER, UUID(k)) for k in sorted(scheme.members()))
    if payload.lender_id:
        subjects.append((AntifraudSubjectType.MEMBER, payload.lender_id))
    await require_antifraud_action_allowed(session, cooperative_id=coop, subjects=tuple(subjects))
    bids = []
    charges = {}
    for order in payload.bids:
        key = str(order.buyer_id)
        if key in charges:
            raise risk_error("CYCLE_INVALID")
        ensure_unit_scale(order.budget, unit)
        batch = await supply_charges(session, order.buyer_id, order.quantity, supply)
        for c in batch:
            ensure_unit_scale(c.amount, unit)
        charges[key] = batch
        bids.append(
            Bid(
                key,
                order.quantity,
                batch[0].amount,
                batch[1].amount if len(batch) > 1 else Decimal(0),
                order.budget,
            )
        )
    contracts, held, unconfirmed = await payment_calendar(
        session, pool.unit, view.as_of, horizon, original_dates=True
    )
    market = Market(
        str(route.seller_id),
        str(supply.carrier),
        route.free,
        (route.dispatch - start).days,
        (route.delivery - start).days,
        (route.due - start).days,
        unit,
        scale,
        supply.offer.divisible,
    )
    result = evaluate(
        contracts,
        bids,
        {str(m): v for m, v in payload.cash.items()},
        start,
        market,
        t,
        str(payload.lender_id) if payload.lender_id else None,
        {k: lot.scale for k, lot in linked.items()},
    )
    if continuity and shock:
        with localcontext(prec=112):
            continuity.check(result.trial, result.bids, shock)
    if outlook:
        with localcontext(prec=112):
            outlook.check(result)
    blocked: set[PathKey] = set()
    long_blocked: set[PathKey] = set()
    best = None
    failed = 0
    for candidate in result.eligible:
        # Each new batch is conditional on closing the previous batch. Check the
        # gross sale and the peak concurrent repayment together, without netting.
        proposed = [c for buyer in candidate.buyers for c in charges[buyer]]
        # The first run includes any one-time stock build as well as the
        # repeat order. Check each gross invoice, even if a buyer also works.
        first = candidate.periods[0]
        if candidate.peak_draw and payload.lender_id:
            with localcontext(prec=80):
                peak = max(p.draw + p.fee for p in candidate.periods)
            proposed.append(
                Charge(
                    route.seller_id,
                    payload.lender_id,
                    peak,
                    supply.offer.fulfillment_deadline,
                    False,
                )
            )
        try:
            await preview_trade(
                session, coop, view.unit, proposed + _production(first, route.seller_id)
            )
        except DomainError as error:
            if not error.code.startswith("RISK_TRADE_") or not error.code.endswith("_EXCEEDED"):
                raise
            failed += 1
            continue
        best = candidate
        # A different supplier changes gross exposure even for the same
        # material and price. Veto only the affected combination.
        for scheme in plans:
            if not scheme.alternatives or (
                scheme is continuity and shock and shock.period >= CYCLES
            ):
                continue
            group = tuple(b for b in result.bids if b.buyer in candidate.buyers)
            for option in routes(result.trial, scheme):
                route_key = path_key(option)
                if route_key == path_key(result.trial):
                    continue
                with localcontext(prec=112):
                    plan = reroute(option, candidate.periods[1], group)
                if not plan:
                    continue
                try:
                    await preview_trade(
                        session, coop, view.unit, proposed + _production(plan, route.seller_id)
                    )
                except DomainError as error:
                    if not error.code.startswith("RISK_TRADE_") or not error.code.endswith(
                        "_EXCEEDED"
                    ):
                        raise
                    (long_blocked if scheme is outlook else blocked).add(route_key)
        break
    projected = None
    outlook_held = outlook_unconfirmed = None
    if best and outlook:
        full, outlook_held, outlook_unconfirmed = await payment_calendar(
            session, pool.unit, view.as_of, (extended_end - start).days, original_dates=True
        )
        projected = forecast(result, best, outlook, full, long_blocked)
    return CycleReport(
        view.as_of,
        end,
        route.valid_until,
        view.unit,
        route.unit,
        result.baseline,
        best,
        result.checked,
        result.blocked,
        failed,
        result.example,
        held,
        unconfirmed,
        disrupt(result, best, shock) if best and shock and not policy else None,
        respond(result, best, shock, policy, blocked) if best and shock and policy else None,
        projected,
        outlook_held,
        outlook_unconfirmed,
    )
