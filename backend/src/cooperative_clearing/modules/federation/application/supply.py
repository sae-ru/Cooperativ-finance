"""Local signed supply for optional planning. Does not reserve goods or transport."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.federation.application.discovery import DiscoveryService
from cooperative_clearing.modules.federation.application.reciprocity import reserved_quantities
from cooperative_clearing.modules.federation.domain.discovery import (
    CostStatus,
    FreshnessStatus,
    calculate_landed_cost,
)
from cooperative_clearing.modules.federation.infrastructure.discovery_models import (
    FederatedOffer,
    LogisticsQuote,
)
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class SupplyRoute:
    id: UUID
    seller_id: UUID
    product: str
    grade: str
    unit: str
    free: Decimal
    minimum: Decimal
    divisible: bool
    price: Decimal
    fees: Decimal
    destination: str
    delivery: date
    due: date
    valid_until: datetime
    equivalent: str
    dispatch: date


@dataclass(frozen=True)
class Supply:
    route: SupplyRoute
    offer: FederatedOffer
    quote: LogisticsQuote
    carrier: UUID
    resources: tuple[str, str, str]


@dataclass(frozen=True)
class SupplyBook:
    routes: dict[UUID, Supply]
    limits: dict[str, Decimal]


def _factory(offer: FederatedOffer) -> str:
    return f"production:{offer.publisher_member_id}:{offer.product_code}:{offer.unit_code}"


def _offer_ref(offer: FederatedOffer) -> str:
    return f"offer:{offer.offer_id}:{offer.offer_version}"


def _quote_ref(quote: LogisticsQuote) -> str:
    return f"quote:{quote.quote_id}:{quote.quote_version}"


def _route(
    offer: FederatedOffer, quote: LogisticsQuote, seller: UUID, carrier: UUID, free: Decimal
) -> SupplyRoute:
    cost = calculate_landed_cost(
        quantity=Decimal(1),
        unit_price=offer.unit_price,
        mandatory_fee_per_unit=offer.mandatory_fee_per_unit,
        quote_components={k: Decimal(str(v)) for k, v in quote.cost_components.items()},
        quote_status=CostStatus.CONFIRMED,
    )
    price = offer.unit_price + offer.mandatory_fee_per_unit
    delivery = quote.delivery_until.astimezone(UTC).date()
    due = offer.fulfillment_deadline.astimezone(UTC).date()
    # Preserve price structure, quality, logistics beneficiary and both daily cutoffs.
    equivalent = payload_hash(
        [
            offer.product_code,
            offer.unit_code,
            offer.unit_scale,
            offer.quality_grade,
            sorted(offer.certificate_refs),
            offer.handling_requirements,
            offer.counterparty_policy,
            offer.geography_policy,
            offer.guarantee_terms,
            offer.price_policy_version,
            str(offer.unit_price),
            str(offer.mandatory_fee_per_unit),
            quote.destination_region,
            delivery.isoformat(),
            due.isoformat(),
            {k: format(Decimal(str(v)).normalize(), "f") for k, v in quote.cost_components.items()},
            str(carrier) if cost.logistics_cost else None,
            quote.assumptions,
            str(quote.liability_limit),
            quote.custody_transfers,
        ]
    )
    return SupplyRoute(
        quote.id,
        seller,
        offer.product_code,
        offer.quality_grade,
        offer.unit_code,
        free,
        offer.minimum_batch,
        offer.divisible,
        price,
        cost.landed_cost - price,
        quote.destination_region,
        delivery,
        due,
        min(
            offer.valid_until,
            offer.availability_until,
            offer.fulfillment_deadline,
            quote.valid_until,
            quote.delivery_until,
        ),
        equivalent,
        quote.delivery_from.astimezone(UTC).date(),
    )


async def local_supply(
    session: AsyncSession,
    service: DiscoveryService,
    coop: UUID,
    code: str,
    active: set[UUID],
    now: datetime,
    end: date,
) -> SupplyBook:
    """One shared producer/product ceiling across listings and a separate ceiling per route."""
    offers = list(
        await session.scalars(
            select(FederatedOffer).where(
                FederatedOffer.cooperative_id == coop,
                FederatedOffer.external_node_id.is_(None),
                FederatedOffer.publisher_member_id.in_(active),
            )
        )
    )
    latest = {o.offer_id: o for o in sorted(offers, key=lambda o: o.offer_version)}
    candidates = {
        o.id: o
        for o in latest.values()
        if o.status == "ACTIVE"
        and o.valuation_unit == code
        and not o.quantity_is_band
        and o.availability_from
        <= now
        < min(o.availability_until, o.valid_until, o.fulfillment_deadline)
        and o.fulfillment_deadline.astimezone(UTC).date() <= end
        and o.signed_at <= now
    }
    if not candidates:
        return SupplyBook({}, {})
    quotes = list(
        (
            await session.execute(
                select(LogisticsQuote, SignedEvent.actor_person_id)
                .join(SignedEvent, SignedEvent.event_id == LogisticsQuote.issued_event_id)
                .where(
                    LogisticsQuote.cooperative_id == coop, LogisticsQuote.external_node_id.is_(None)
                )
                .order_by(LogisticsQuote.quote_version, LogisticsQuote.id)
            )
        ).all()
    )
    current = {q.quote_id: (q, m) for q, m in quotes}
    refs = {_offer_ref(o) for o in offers} | {_quote_ref(q) for q, _ in quotes}
    reserved = await reserved_quantities(session, refs, now)
    with localcontext(prec=80):
        # Never sum aliases for a single factory. Prior versions and committed orders
        # continue to consume capacity, including offers denominated in another unit.
        taken: dict[str, Decimal] = defaultdict(Decimal)
        for item in offers:
            held = reserved[_offer_ref(item)]
            taken[_factory(item)] += held
            taken[f"offer:{item.offer_id}"] += held
        for q, _ in quotes:
            taken[f"quote:{q.quote_id}"] += reserved[_quote_ref(q)]
        limits: dict[str, Decimal] = {}
        routes = {}
        verified_routes = []
        verified: dict[UUID, bool] = {}
        for quote, carrier in current.values():
            offer = candidates.get(quote.offer_record_id)
            if (
                not offer
                or not offer.publisher_member_id
                or quote.status != "ACTIVE"
                or quote.cost_status != CostStatus.CONFIRMED
                or quote.valuation_unit != code
                or quote.unit_code != offer.unit_code
                or carrier not in active
                or not quote.signed_at <= now < min(quote.valid_until, quote.delivery_until)
                or quote.delivery_until.astimezone(UTC).date()
                > offer.fulfillment_deadline.astimezone(UTC).date()
            ):
                continue
            if offer.id not in verified:
                check = await service.verify_offer(
                    session, offer, live=True, maximum_age_seconds=604800
                )
                verified[offer.id] = (
                    check.valid and check.freshness == FreshnessStatus.LIVE_VERIFIED
                )
            if not verified[offer.id]:
                continue
            check = await service.verify_quote(session, quote)
            if not check.valid or check.freshness != FreshnessStatus.LIVE_VERIFIED:
                continue
            factory, stock, transport = _factory(offer), _offer_ref(offer), _quote_ref(quote)
            limits[stock] = max(ZERO, offer.quantity_available - taken[f"offer:{offer.offer_id}"])
            limits[transport] = max(ZERO, quote.capacity - taken[f"quote:{quote.quote_id}"])
            limits[factory] = max(
                limits.get(factory, ZERO), offer.quantity_available - taken[factory]
            )
            verified_routes.append(
                (offer, quote, offer.publisher_member_id, carrier, (factory, stock, transport))
            )
        # Resolve the shared ceiling before sizing individual routes. A reservation
        # on another listing consumes shared capacity, not this listing's stock.
        for offer, quote, seller, carrier, resources in verified_routes:
            free = min(limits[k] for k in resources)
            if free < offer.minimum_batch or (
                not offer.divisible and free < offer.quantity_available
            ):
                continue
            route = _route(offer, quote, seller, carrier, free)
            routes[quote.id] = Supply(route, offer, quote, carrier, resources)
        return SupplyBook(routes, limits)
