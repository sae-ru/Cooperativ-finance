"""Build the consideration of local marketplace purchases from accepted deliveries."""

from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.domain.engine import (
    CALCULATION_PRECISION,
    SettlementBasis,
    clearing_error,
)
from cooperative_clearing.modules.exchange.infrastructure.models import (
    AcceptanceRecord,
    Deal,
    DealTermsVersion,
    Fulfillment,
    Obligation,
)
from cooperative_clearing.modules.journal.domain.crypto import payload_hash


async def marketplace_bases(
    session: AsyncSession, obligations: list[Obligation], unit_code: str, cutoff: datetime
) -> dict[UUID, tuple[SettlementBasis | None, str | None]]:
    """Return a basis or an explicit hold for each marketplace consideration.

    The (deal, sequence number) and (fulfillment, acceptance) relations are unique.
    Never infer a price or supply link from an old deal's title, amount or position.
    """
    if not obligations:
        return {}
    deals = {row.deal_id for row in obligations}
    purchase_ids = set(
        await session.scalars(
            select(Deal.id).where(Deal.id.in_(deals), Deal.source_purchase_intent_id.is_not(None))
        )
    )
    if not purchase_ids:
        return {}
    rows = await session.execute(
        select(Deal, DealTermsVersion, Obligation)
        .join(DealTermsVersion, DealTermsVersion.deal_id == Deal.id)
        .join(Obligation, Obligation.deal_id == Deal.id)
        .where(
            Deal.id.in_(purchase_ids),
            DealTermsVersion.terms_version == Deal.terms_version,
            Obligation.terms_version == Deal.terms_version,
        )
        .execution_options(populate_existing=True)
    )
    contracts: dict[UUID, tuple[Deal, DealTermsVersion]] = {}
    supplies: dict[tuple[UUID, int], Obligation] = {}
    for deal, terms, source in rows:
        contracts[deal.id] = deal, terms
        if source.subject_type in {"PRODUCT", "SERVICE"}:
            supplies[deal.id, source.sequence_no] = source
    if contracts.keys() != purchase_ids:
        raise clearing_error("SETTLEMENT_BASIS_REQUIRED", 409)

    accepted: dict[UUID, list[tuple[str, Decimal]]] = defaultdict(list)
    totals: dict[UUID, Decimal] = defaultdict(Decimal)
    records = await session.execute(
        select(Fulfillment, AcceptanceRecord)
        .join(AcceptanceRecord, AcceptanceRecord.fulfillment_id == Fulfillment.id)
        .where(Fulfillment.obligation_id.in_([item.id for item in supplies.values()]))
        .order_by(AcceptanceRecord.event_id)
        .execution_options(populate_existing=True)
    )
    recipients = {source.id: source.creditor_member_id for source in supplies.values()}
    for fulfillment, receipt in records:
        if (
            receipt.event_id != fulfillment.accepted_event_id
            or receipt.accepted_quantity != fulfillment.accepted_quantity
            or receipt.accepted_by_member_id != recipients[fulfillment.obligation_id]
            or (receipt.decision == "REJECTED") != (receipt.accepted_quantity == 0)
        ):
            raise clearing_error("SETTLEMENT_BASIS_INVALID", 409)
        with localcontext(prec=CALCULATION_PRECISION):
            totals[fulfillment.obligation_id] += receipt.accepted_quantity
        if receipt.accepted_quantity > 0 and receipt.created_at < cutoff:
            accepted[fulfillment.obligation_id].append(
                (str(receipt.event_id), receipt.accepted_quantity)
            )

    result: dict[UUID, tuple[SettlementBasis | None, str | None]] = {}
    for item in obligations:
        if item.deal_id not in contracts:
            continue
        deal, terms = contracts[item.deal_id]
        valuation = terms.terms_payload.get("valuation")
        if (
            not isinstance(valuation, dict)
            or type(valuation.get("source_sequence")) is not int
            or valuation.get("ledger_unit") != unit_code
            or str(valuation.get("display_unit")).upper() != unit_code
        ):
            result[item.id] = None, "SETTLEMENT_BASIS_REQUIRED"
            continue
        # The carrier's delivery mark does not prove acceptance of the delivery fee.
        if item.subject_type == "LOGISTICS":
            result[item.id] = None, "DELIVERY_ACCEPTANCE_REQUIRED"
            continue
        supply = supplies.get((deal.id, valuation["source_sequence"]))
        if (
            supply is None
            or supply.cooperative_id != item.cooperative_id
            or item.terms_version != terms.terms_version
            or deal.terms_hash != terms.terms_hash
            or payload_hash(terms.terms_payload) != terms.terms_hash
            or valuation.get("seller_sequence") != item.sequence_no
            or item.subject_type != "OTHER"
            or supply.creditor_member_id != item.debtor_member_id
            or supply.debtor_member_id != item.creditor_member_id
        ):
            raise clearing_error("SETTLEMENT_BASIS_INVALID", 409)
        receipts = tuple(accepted[supply.id])
        with localcontext(prec=CALCULATION_PRECISION):
            try:
                price = Decimal(str(valuation["unit_price"]))
                fee = Decimal(str(valuation["mandatory_fee_per_unit"]))
                goods = Decimal(str(valuation["goods_cost"]))
                mandatory = Decimal(str(valuation["mandatory_cost"]))
            except (KeyError, InvalidOperation) as exc:
                raise clearing_error("SETTLEMENT_BASIS_INVALID", 409) from exc
            if (
                not all(v.is_finite() and v >= 0 for v in (price, fee, goods, mandatory))
                or price * supply.quantity_total != goods
                or fee * supply.quantity_total > mandatory
                or goods + mandatory != item.quantity_total
                or totals[supply.id] != supply.quantity_fulfilled
            ):
                raise clearing_error("SETTLEMENT_BASIS_INVALID", 409)
            # Fixed ancillary charges have no independent acceptance in this contract.
            basis = SettlementBasis(
                source_id=str(supply.id),
                source_version=supply.version,
                terms_hash=terms.terms_hash,
                ordered=supply.quantity_total,
                unit_price=price + fee,
                ceiling=item.quantity_total,
                paid=item.quantity_fulfilled,
                previous=item.quantity_cleared,
                receipts=receipts,
            )
        reason = None
        if deal.status == "DISPUTED" or supply.status == "DISPUTED":
            reason = "DISPUTED"
        elif supply.status not in {"ACTIVE", "OVERDUE", "PARTIALLY_FULFILLED", "FULFILLED"}:
            reason = "SUPPLY_BLOCKED"
        result[item.id] = basis, reason
    return result
