"""Private, read-only alternatives for a buyer's existing catalog search."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.service import ClearingService
from cooperative_clearing.modules.clearing.domain.early_warning import marginal_bilateral
from cooperative_clearing.modules.clearing.domain.engine import (
    ALGORITHM_VERSION,
    CALCULATION_PRECISION,
    ClearingInputEntry,
)
from cooperative_clearing.modules.clearing.infrastructure.models import ClearingPolicy
from cooperative_clearing.modules.exchange.infrastructure.models import Obligation
from cooperative_clearing.modules.federation.application.common import federation_actor
from cooperative_clearing.modules.federation.application.discovery import (
    PURCHASE_CREATE_ROLES,
    DiscoveryService,
    SearchCandidate,
)
from cooperative_clearing.modules.federation.domain.discovery import CostStatus, FreshnessStatus
from cooperative_clearing.modules.federation.infrastructure.discovery_models import (
    FederatedOffer,
    PurchaseIntent,
    ReservationReceipt,
)
from cooperative_clearing.modules.federation.infrastructure.reservation_models import (
    PeerResourceReservation,
)
from cooperative_clearing.modules.identity.domain.types import Principal
from cooperative_clearing.modules.inventory.domain.types import ensure_unit_scale
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.risk.application.antifraud_enforcement import (
    require_antifraud_action_allowed,
)
from cooperative_clearing.modules.risk.application.trade import order_charges, preview_trade
from cooperative_clearing.modules.risk.domain.types import AntifraudSubjectType
from cooperative_clearing.shared.domain.errors import DomainError


@dataclass(frozen=True, slots=True)
class PurchaseAlternative:
    offer_record_id: UUID
    quote_record_id: UUID
    policy_version: int
    unit: str
    landed_cost: Decimal
    additional_offset: Decimal
    remaining_cost: Decimal
    supplier_orders_28d: int
    local_orders_28d: int
    as_of: datetime
    valid_until: datetime


async def reserved_quantities(
    session: AsyncSession, references: set[str], now: datetime
) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for model in (ReservationReceipt, PeerResourceReservation):
        rows = await session.execute(
            select(model.resource_ref, func.sum(model.amount))
            .where(
                model.resource_ref.in_(references),
                or_(
                    model.status == "COMMITTED",
                    and_(model.status == "ACTIVE", model.expires_at > now),
                ),
            )
            .group_by(model.resource_ref)
        )
        with localcontext(prec=CALCULATION_PRECISION):
            for ref, amount in rows:
                totals[ref] += amount
    return totals


async def alternatives(
    session: AsyncSession,
    service: DiscoveryService,
    principal: Principal,
    candidates: list[SearchCandidate],
    quantity: Decimal,
) -> list[PurchaseAlternative]:
    actor = await federation_actor(session, principal, PURCHASE_CREATE_ROLES)
    coop = await service._cooperative_id_for_actor(session, actor)
    buyer = actor.person_id
    now = datetime.now(UTC)
    local = [
        c
        for c in candidates
        if c.offer.cooperative_id == coop
        and c.offer.external_node_id is None
        and c.offer.publisher_member_id not in {buyer, None}
        and c.offer.status == "ACTIVE"
        and not c.offer.quantity_is_band
        and c.offer.availability_from <= now < c.offer.availability_until
        and min(c.offer.fulfillment_deadline, c.offer.valid_until) > now
        and c.signature_verified
        and c.freshness in {FreshnessStatus.LIVE_VERIFIED, FreshnessStatus.SIGNED_CACHED}
        and c.cost_status is CostStatus.CONFIRMED
        and c.quote is not None
        and c.quote.external_node_id is None
        and c.quote.cooperative_id == coop
        and c.quote.status == "ACTIVE"
        and min(c.quote.delivery_until, c.quote.valid_until) > now
    ]
    if not local:
        return []
    code = local[0].offer.valuation_unit.upper()
    unit = await session.scalar(
        select(UnitOfMeasure).where(
            UnitOfMeasure.cooperative_id == coop,
            UnitOfMeasure.code == code,
            UnitOfMeasure.status == "ACTIVE",
            UnitOfMeasure.dimension == "VALUATION",
        )
    )
    if unit is None:
        return []
    policy = await session.scalar(
        select(ClearingPolicy).where(
            ClearingPolicy.cooperative_id == coop,
            ClearingPolicy.valuation_unit_id == unit.id,
            ClearingPolicy.status == "ACTIVE",
        )
    )
    if (
        policy is None
        or policy.decimal_scale != unit.decimal_scale
        or policy.algorithm_version != ALGORITHM_VERSION
    ):
        return []
    policy = await ClearingService._active_policy(session, policy.id)
    parameters = ClearingService._policy_parameters(policy)
    sellers = {c.offer.publisher_member_id for c in local}
    # No search over other members' obligations. Each candidate is an independent option.
    obligations = list(
        await session.scalars(
            select(Obligation)
            .where(
                Obligation.cooperative_id == coop,
                Obligation.unit_id == unit.id,
                Obligation.clearing_allowed.is_(True),
                Obligation.quantity_total
                > Obligation.quantity_fulfilled + Obligation.quantity_cleared,
                or_(
                    and_(
                        Obligation.debtor_member_id == buyer,
                        Obligation.creditor_member_id.in_(sellers),
                    ),
                    and_(
                        Obligation.creditor_member_id == buyer,
                        Obligation.debtor_member_id.in_(sellers),
                    ),
                ),
            )
            .order_by(Obligation.id)
        )
    )
    if not obligations:
        return []
    entries = await ClearingService.current_entries(
        session, obligations, unit, now, policy.maximum_per_obligation
    )
    pairs: dict[UUID, list[ClearingInputEntry]] = defaultdict(list)
    for row, e in zip(obligations, entries, strict=True):
        other = row.creditor_member_id if row.debtor_member_id == buyer else row.debtor_member_id
        pairs[other].append(e)

    refs = {f"offer:{c.offer.offer_id}:{c.offer.offer_version}" for c in local}
    refs.update(f"quote:{c.quote.quote_id}:{c.quote.quote_version}" for c in local if c.quote)
    used = await reserved_quantities(session, refs, now)
    # Only the buyer's completed local orders for this product and unit count.
    history = dict(
        (
            await session.execute(
                select(FederatedOffer.publisher_member_id, func.count(PurchaseIntent.id))
                .join(PurchaseIntent, PurchaseIntent.offer_record_id == FederatedOffer.id)
                .where(
                    PurchaseIntent.cooperative_id == coop,
                    PurchaseIntent.buyer_member_id == buyer,
                    PurchaseIntent.status == "COMMITTED",
                    PurchaseIntent.committed_at <= now,
                    PurchaseIntent.committed_at > now - timedelta(days=28),
                    FederatedOffer.cooperative_id == coop,
                    FederatedOffer.external_node_id.is_(None),
                    FederatedOffer.publisher_member_id != buyer,
                    FederatedOffer.product_code == local[0].offer.product_code,
                    FederatedOffer.unit_code == local[0].offer.unit_code,
                    FederatedOffer.valuation_unit == local[0].offer.valuation_unit,
                )
                .group_by(FederatedOffer.publisher_member_id)
            )
        )
        .tuples()
        .all()
    )
    latest = dict(
        (
            await session.execute(
                select(FederatedOffer.offer_id, func.max(FederatedOffer.offer_version))
                .where(FederatedOffer.offer_id.in_({c.offer.offer_id for c in local}))
                .group_by(FederatedOffer.offer_id)
            )
        )
        .tuples()
        .all()
    )
    output = []
    for c in local:
        offer, quote = c.offer, c.quote
        seller = offer.publisher_member_id
        if (
            quote is None
            or seller is None
            or seller not in pairs
            or offer.valuation_unit.upper() != code
            or latest.get(offer.offer_id) != offer.offer_version
            or c.landed_cost is None
            or c.logistics_cost is None
            or c.mandatory_cost is None
        ):
            continue
        with localcontext(prec=CALCULATION_PRECISION):
            if (
                quantity + used[f"offer:{offer.offer_id}:{offer.offer_version}"]
                > offer.quantity_available
                or quantity + used[f"quote:{quote.quote_id}:{quote.quote_version}"] > quote.capacity
            ):
                continue
            # Fixed ancillary fees and freight have no goods acceptance basis.
            amount = quantity * (offer.unit_price + offer.mandatory_fee_per_unit)
            if amount <= 0:
                continue
            draft = ClearingInputEntry(
                "~what-if",
                str(buyer),
                str(seller),
                str(unit.id),
                amount,
                1,
                "B",
                risk_limit=policy.maximum_per_obligation,
            )
            offset = marginal_bilateral(tuple(pairs[seller]), draft, parameters)
            remaining = c.landed_cost - offset
            goods = quantity * offer.unit_price
        if not offset:
            continue
        event = await session.get(SignedEvent, quote.issued_event_id)
        if event is None:
            continue
        try:
            ensure_unit_scale(quantity, offer.unit_scale)
            await require_antifraud_action_allowed(
                session,
                cooperative_id=coop,
                subjects=(
                    (AntifraudSubjectType.MEMBER, buyer),
                    (AntifraudSubjectType.OFFER, offer.offer_id),
                    (AntifraudSubjectType.LOGISTICS_QUOTE, quote.quote_id),
                ),
            )
            charges = order_charges(
                buyer,
                seller,
                event.actor_person_id,
                {
                    "goods_cost": goods,
                    "mandatory_cost": c.mandatory_cost,
                    "logistics_cost": c.logistics_cost,
                    "landed_cost": c.landed_cost,
                },
                goods_due=offer.fulfillment_deadline,
                freight_due=quote.delivery_until,
            )
            await preview_trade(session, coop, code, charges)
        except DomainError:
            # Never disclose other parties' risk limits, holds or balances to the buyer.
            continue
        output.append(
            PurchaseAlternative(
                offer.id,
                quote.id,
                policy.policy_version,
                code,
                c.landed_cost,
                offset,
                remaining,
                history.get(seller, 0),
                sum(history.values()),
                now,
                min(
                    offer.valid_until,
                    offer.availability_until,
                    offer.fulfillment_deadline,
                    quote.valid_until,
                    quote.delivery_until,
                ),
            )
        )
    return output
