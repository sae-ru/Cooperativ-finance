"""Read free physical balances for a private manufacturing scenario. Never reserve a lot."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.inventory.domain.types import ensure_unit_scale
from cooperative_clearing.modules.inventory.infrastructure.models import (
    InventoryLot,
    Product,
    UnitOfMeasure,
    Warehouse,
)
from cooperative_clearing.modules.rights.infrastructure.models import LotBalance
from cooperative_clearing.modules.risk.domain.demand import Switch
from cooperative_clearing.modules.risk.domain.production import Material, ProductionPlan
from cooperative_clearing.modules.risk.domain.types import risk_error


@dataclass(frozen=True, slots=True)
class MaterialLot:
    id: UUID
    number: str
    sku: str
    unit: str
    scale: int
    free: Decimal
    expires_at: datetime | None


async def local_materials(session: AsyncSession, coop: UUID, now: datetime) -> list[MaterialLot]:
    lots = await session.execute(
        select(InventoryLot, LotBalance, Product.sku, UnitOfMeasure)
        .join(LotBalance, LotBalance.lot_id == InventoryLot.id)
        .join(UnitOfMeasure, UnitOfMeasure.id == InventoryLot.unit_id)
        .join(Product, Product.id == InventoryLot.product_id)
        .join(Warehouse, Warehouse.id == InventoryLot.warehouse_id)
        .where(
            InventoryLot.cooperative_id == coop,
            Product.cooperative_id == coop,
            Warehouse.cooperative_id == coop,
            UnitOfMeasure.cooperative_id == coop,
            InventoryLot.status == "VERIFIED",
            InventoryLot.verified_event_id.is_not(None),
            InventoryLot.current_quantity > 0,
            InventoryLot.continuity_hold_case_id.is_(None),
            Warehouse.status == "ACTIVE",
            Product.status == "ACTIVE",
            UnitOfMeasure.status == "ACTIVE",
            UnitOfMeasure.dimension != "VALUATION",
            LotBalance.backing_shortfall_quantity == 0,
            LotBalance.available_quantity > 0,
            LotBalance.verified_quantity == InventoryLot.current_quantity,
            or_(InventoryLot.expires_at > now, InventoryLot.expires_at.is_(None)),
        )
        .order_by(Product.sku, InventoryLot.lot_number, InventoryLot.id)
    )
    return [
        MaterialLot(
            lot.id,
            lot.lot_number,
            sku,
            unit.code,
            unit.decimal_scale,
            balance.available_quantity,
            lot.expires_at,
        )
        for lot, balance, sku, unit in lots
    ]


def linked_materials(materials: list[Material], lots: list[MaterialLot]) -> dict[str, MaterialLot]:
    linked = {}
    catalog = {m.id: m for m in lots}
    for m in materials:
        if m.lot_id is None:
            continue
        lot = catalog.get(m.lot_id)
        if not lot or m.unit != lot.unit or m.stock > lot.free:
            raise risk_error("PRODUCTION_STALE", 409)
        ensure_unit_scale(m.stock, lot.scale)
        ensure_unit_scale(m.booked, lot.scale)
        linked[m.code] = lot
    return linked


def check_inputs(
    plan: ProductionPlan, lots: list[MaterialLot], orders: list[Switch], now: datetime
) -> None:
    """The user may reserve less than a lot's free balance, never more."""
    if plan.start != now.date():
        raise risk_error("PRODUCTION_STALE", 409)
    linked = linked_materials(plan.materials, lots)
    with localcontext(prec=80):
        for s in orders:
            pair = plan.jobs.get(s.order.key)
            if not pair:
                raise risk_error("PRODUCTION_INVALID")
            for job in (pair.original, pair.alternative):
                day = now.date() + timedelta(days=job.day - 1)
                for code, rate in job.parts.items():
                    lot_input = linked.get(code)
                    if lot_input:
                        if (
                            lot_input.expires_at
                            and lot_input.expires_at.astimezone(UTC).date() <= day
                        ):
                            raise risk_error("PRODUCTION_STALE", 409)
                        ensure_unit_scale(s.quantity * rate, lot_input.scale)
