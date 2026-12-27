"""Private recovery basket on a read-only snapshot, with no purchase or credit command."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.payment_calendar import payment_calendar
from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.federation.application.discovery import DiscoveryService
from cooperative_clearing.modules.federation.application.supply import (
    Supply,
    SupplyBook,
    SupplyRoute,
    local_supply,
)
from cooperative_clearing.modules.federation.domain.discovery import (
    CostStatus,
    calculate_landed_cost,
)
from cooperative_clearing.modules.inventory.domain.types import ensure_unit_scale
from cooperative_clearing.modules.risk.application.antifraud_enforcement import (
    require_antifraud_action_allowed,
)
from cooperative_clearing.modules.risk.application.production import (
    MaterialLot,
    check_inputs,
    local_materials,
)
from cooperative_clearing.modules.risk.application.reserve import Pool
from cooperative_clearing.modules.risk.application.trade import Charge, order_charges, preview_trade
from cooperative_clearing.modules.risk.domain.demand import (
    MAX_ORDERS,
    DemandOutcome,
    Switch,
    optimize,
)
from cooperative_clearing.modules.risk.domain.production import ProductionPlan
from cooperative_clearing.modules.risk.domain.types import AntifraudSubjectType, risk_error
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.domain.errors import DomainError

Amount = Annotated[Decimal, Field(ge=0, max_digits=38, decimal_places=12)]


class FutureOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    buyer_id: UUID
    original: UUID
    alternative: UUID
    quantity: Decimal = Field(gt=0, max_digits=38, decimal_places=12)
    spare: Amount


class DemandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orders: list[FutureOrder] = Field(min_length=1, max_length=MAX_ORDERS)
    cash: dict[UUID, Amount]
    max_loss_bps: int = Field(ge=0, le=10000, strict=True)
    production: ProductionPlan | None = None


@dataclass(frozen=True, slots=True)
class SupplyCatalog:
    unit: str
    as_of: datetime
    through: date
    members: list[str]
    routes: list[SupplyRoute]
    materials: list[MaterialLot]


@dataclass(frozen=True, slots=True)
class DemandReport:
    unit: str
    as_of: datetime
    through: date
    valid_until: datetime
    baseline: DemandOutcome
    capacity_only: DemandOutcome
    best: DemandOutcome
    checked: int
    over_capacity: int
    unsafe: int
    failed_limits: int
    held: Decimal
    unconfirmed: Decimal
    first_window: DemandOutcome | None
    blocked: dict[str, int]


async def catalog(
    session: AsyncSession, settings: Settings, pool: Pool
) -> tuple[SupplyCatalog, SupplyBook]:
    now = datetime.now(UTC)
    end = now.date() + timedelta(days=27)
    supply = await local_supply(
        session,
        DiscoveryService(settings),
        pool.policy.cooperative_id,
        pool.unit.code,
        {UUID(m) for m in pool.active},
        now,
        end,
    )
    return SupplyCatalog(
        pool.unit.code,
        now,
        end,
        sorted(pool.active),
        sorted((r.route for r in supply.routes.values()), key=lambda r: (r.product, r.id)),
        await local_materials(session, pool.policy.cooperative_id, now),
    ), supply


async def supply_charges(
    session: AsyncSession, buyer: UUID, quantity: Decimal, s: Supply
) -> list[Charge]:
    offer, quote = s.offer, s.quote
    if (
        buyer == s.route.seller_id
        or quantity < offer.minimum_batch
        or (not offer.divisible and quantity != offer.quantity_available)
    ):
        raise risk_error("DEMAND_INVALID")
    ensure_unit_scale(quantity, offer.unit_scale)
    await require_antifraud_action_allowed(
        session,
        cooperative_id=offer.cooperative_id,
        subjects=(
            (AntifraudSubjectType.MEMBER, buyer),
            (AntifraudSubjectType.OFFER, offer.offer_id),
            (AntifraudSubjectType.LOGISTICS_QUOTE, quote.quote_id),
        ),
    )
    cost = calculate_landed_cost(
        quantity=quantity,
        unit_price=offer.unit_price,
        mandatory_fee_per_unit=offer.mandatory_fee_per_unit,
        quote_components={k: Decimal(str(v)) for k, v in quote.cost_components.items()},
        quote_status=CostStatus.CONFIRMED,
    )
    return order_charges(
        buyer,
        s.route.seller_id,
        s.carrier,
        {
            "goods_cost": cost.goods_cost,
            "mandatory_cost": cost.mandatory_cost,
            "logistics_cost": cost.logistics_cost,
            "landed_cost": cost.landed_cost,
        },
        goods_due=offer.fulfillment_deadline,
        freight_due=quote.delivery_until,
    )


async def plan_demand(
    session: AsyncSession, settings: Settings, pool: Pool, payload: DemandRequest
) -> DemandReport:
    view, book = await catalog(session, settings, pool)
    if not {str(m) for m in payload.cash} <= pool.active:
        raise risk_error("DEMAND_INVALID")
    for value in payload.cash.values():
        ensure_unit_scale(value, pool.unit.decimal_scale)
    days = 83 if payload.production else 27
    through = view.as_of.date() + timedelta(days=days)
    current, held, unconfirmed = await payment_calendar(
        session, pool.unit, view.as_of, days, original_dates=True
    )
    limits = book.limits.copy()
    spare: dict[str, Decimal] = {}
    orders = []
    charges: dict[str, tuple[list[Charge], list[Charge]]] = {}
    expiries = []
    for index, row in enumerate(payload.orders, 1):
        key = str(index)
        source, target = book.routes.get(row.original), book.routes.get(row.alternative)
        if not source or not target:
            raise risk_error("DEMAND_STALE", 409)
        if (
            str(row.buyer_id) not in pool.active
            or source.route.seller_id == target.route.seller_id
            or source.route.equivalent != target.route.equivalent
        ):
            raise risk_error("DEMAND_INVALID")
        # Baseline purchases must fit together. A shortage at the alternative
        # only excludes subsets using that route, leaving smaller orders eligible.
        if row.quantity > source.route.free:
            raise risk_error("DEMAND_CAPACITY", 409)
        expiries.extend([source.route.valid_until, target.route.valid_until])
        original = await supply_charges(session, row.buyer_id, row.quantity, source)
        replacement = await supply_charges(session, row.buyer_id, row.quantity, target)
        if (
            original[0].amount <= 0
            or replacement[0].amount != original[0].amount
            or [(c.amount, c.supplier) for c in original[1:]]
            != [(c.amount, c.supplier) for c in replacement[1:]]
        ):
            raise risk_error("DEMAND_INVALID")
        charges[key] = (original, replacement)
        for charge in original:
            ensure_unit_scale(charge.amount, pool.unit.decimal_scale)
        with localcontext(prec=80):
            for resource in source.resources:
                limits[resource] -= row.quantity
                if limits[resource] < 0:
                    raise risk_error("DEMAND_CAPACITY", 409)
        factory = target.resources[0]
        ensure_unit_scale(row.spare, target.offer.unit_scale)
        spare[factory] = min(spare.get(factory, row.spare), row.spare)
        goods = original[0]
        orders.append(
            Switch(
                Payment(
                    key,
                    str(goods.buyer),
                    str(goods.supplier),
                    source.route.due,
                    goods.amount,
                    False,
                    goods.partial_allowed,
                ),
                str(target.route.seller_id),
                row.quantity,
                target.resources,
                (source.route.dispatch, target.route.dispatch),
            )
        )
        for fee in original[1:]:
            if fee.buyer != fee.supplier:
                current.append(
                    Payment(
                        "freight/" + key,
                        str(fee.buyer),
                        str(fee.supplier),
                        source.route.delivery,
                        fee.amount,
                        False,
                        fee.partial_allowed,
                    )
                )
    for key, amount in spare.items():
        limits[key] = min(limits[key], amount)

    async def check(selected: list[str]) -> None:
        batch = [c for k, pair in charges.items() for c in pair[int(k in selected)]]
        await preview_trade(session, pool.policy.cooperative_id, view.unit, batch)

    if payload.production:
        check_inputs(payload.production, view.materials, orders, view.as_of)
    await check([])
    results = optimize(
        current,
        orders,
        limits,
        {str(m): n for m, n in payload.cash.items()},
        view.as_of.date(),
        through,
        max_loss_bps=payload.max_loss_bps,
        production=payload.production,
        scale=pool.unit.decimal_scale,
    )
    best = results.baseline
    failed = 0
    for option in results.eligible:
        try:
            await check(option.chosen)
        except DomainError as error:
            if not error.code.startswith("RISK_TRADE_") or not error.code.endswith("_EXCEEDED"):
                raise
            failed += 1
            continue
        best = option
        break
    return DemandReport(
        view.unit,
        view.as_of,
        through,
        min(expiries),
        results.baseline,
        results.capacity_only,
        best,
        results.checked,
        results.over_capacity,
        results.unsafe,
        failed,
        held,
        unconfirmed,
        results.first_window,
        results.blocked,
    )
