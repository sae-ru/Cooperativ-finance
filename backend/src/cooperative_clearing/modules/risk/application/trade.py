"""Gross local trade exposure. A reserved order becomes one deal atomically."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.exchange.infrastructure.models import Deal, Obligation
from cooperative_clearing.modules.federation.infrastructure.discovery_models import (
    FederatedOffer,
    LogisticsQuote,
    PurchaseIntent,
)
from cooperative_clearing.modules.inventory.domain.types import ensure_unit_scale
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.risk.application.exposure import lock_cooperative, related_group
from cooperative_clearing.modules.risk.application.liquidity import (
    LiquidityReport,
    active_members,
    assess,
)
from cooperative_clearing.modules.risk.domain.liquidity import VERSION
from cooperative_clearing.modules.risk.domain.types import exact_amount, risk_error
from cooperative_clearing.modules.risk.infrastructure.models import RiskPolicy

LIMIT_KEYS = {"debt", "receivables", "related_debt", "related_receivables"}


def trade_terms(values: Mapping[str, Decimal]) -> dict[str, str]:
    if set(values) != LIMIT_KEYS:
        raise risk_error("TRADE_LIMITS_INVALID")
    return {key: format(exact_amount(value, allow_zero=True), "f") for key, value in values.items()}


def _limits(policy: RiskPolicy, *, proposed: bool = False) -> dict[str, Decimal]:
    raw = policy.terms_payload.get("trade_limits")
    if (
        not isinstance(raw, dict)
        or set(raw) != LIMIT_KEYS
        or (
            payload_hash(policy.terms_payload) != policy.terms_hash
            or policy.terms_payload.get("denomination") != policy.denomination
            or policy.terms_payload.get("cooperative_id") != str(policy.cooperative_id)
            or (not proposed and policy.approved_event_id is None)
        )
    ):
        raise risk_error("TRADE_LIMITS_REQUIRED", 409)
    return {key: exact_amount(Decimal(value), allow_zero=True) for key, value in raw.items()}


def approved_limits(policy: RiskPolicy) -> dict[str, Decimal]:
    return _limits(policy)


@dataclass(frozen=True)
class Charge:
    buyer: UUID
    supplier: UUID
    amount: Decimal
    due: datetime | None = None
    partial_allowed: bool = True


def order_charges(
    buyer: UUID,
    seller: UUID,
    carrier: UUID,
    breakdown: Mapping[str, object],
    *,
    goods_due: datetime | None = None,
    freight_due: datetime | None = None,
) -> list[Charge]:
    with localcontext(prec=80):
        goods = Decimal(str(breakdown["goods_cost"])) + Decimal(str(breakdown["mandatory_cost"]))
        logistics = Decimal(str(breakdown["logistics_cost"]))
        if goods + logistics != Decimal(str(breakdown["landed_cost"])):
            raise risk_error("TRADE_ORDER_INCONSISTENT", 409)
        charges = [Charge(buyer, seller, exact_amount(goods, allow_zero=True), goods_due)]
        if logistics:
            charges.append(Charge(buyer, carrier, exact_amount(logistics), freight_due))
        return charges


async def _positions(
    session: AsyncSession,
    cooperative_id: UUID,
    code: str,
    members: set[UUID],
    replacing: UUID | None = None,
) -> tuple[dict[UUID, Decimal], dict[UUID, Decimal]]:
    # Do not offset debt against receivables. Submitted and disputed sums still count.
    outstanding = (
        Obligation.quantity_total - Obligation.quantity_fulfilled - Obligation.quantity_cleared
    )
    debt: dict[UUID, Decimal] = defaultdict(Decimal)
    receivables: dict[UUID, Decimal] = defaultdict(Decimal)
    for party, totals in (
        (Obligation.debtor_member_id, debt),
        (Obligation.creditor_member_id, receivables),
    ):
        rows = await session.execute(
            select(party, func.sum(outstanding))
            .join(UnitOfMeasure, UnitOfMeasure.id == Obligation.unit_id)
            .where(
                Obligation.cooperative_id == cooperative_id,
                UnitOfMeasure.code == code,
                UnitOfMeasure.dimension == "VALUATION",
                party.in_(members),
                outstanding > 0,
            )
            .group_by(party)
        )
        totals.update({key: Decimal(amount) for key, amount in rows})
    pending = await session.execute(
        select(
            PurchaseIntent.buyer_member_id,
            FederatedOffer.publisher_member_id,
            SignedEvent.actor_person_id,
            PurchaseIntent.landed_cost_breakdown,
        )
        .join(FederatedOffer, FederatedOffer.id == PurchaseIntent.offer_record_id)
        .join(LogisticsQuote, LogisticsQuote.id == PurchaseIntent.quote_record_id)
        .join(SignedEvent, SignedEvent.event_id == LogisticsQuote.issued_event_id)
        .where(
            PurchaseIntent.cooperative_id == cooperative_id,
            PurchaseIntent.id != replacing,
            FederatedOffer.external_node_id.is_(None),
            FederatedOffer.publisher_member_id != PurchaseIntent.buyer_member_id,
            func.upper(FederatedOffer.valuation_unit) == code,
            PurchaseIntent.status.in_(
                ("PREPARING", "GOODS_RESERVED", "PREPARED", "COMMITTING", "CANCELLING", "COMMITTED")
            ),
            ~select(Deal.id).where(Deal.source_purchase_intent_id == PurchaseIntent.id).exists(),
            (
                PurchaseIntent.buyer_member_id.in_(members)
                | FederatedOffer.publisher_member_id.in_(members)
                | SignedEvent.actor_person_id.in_(members)
            ),
        )
    )
    with localcontext(prec=80):
        for buyer, seller, carrier, breakdown in pending:
            for charge in order_charges(buyer, seller, carrier, breakdown):
                debt[charge.buyer] += charge.amount
                receivables[charge.supplier] += charge.amount
    return debt, receivables


async def review_calendar(
    session: AsyncSession,
    policy: RiskPolicy,
    simulation: tuple[int, int, Decimal | None] | None = None,
) -> tuple[LiquidityReport, list[Payment]]:
    if policy.status not in {"PROPOSED", "ACTIVE"} or ("liquidity" in policy.terms_payload) == (
        simulation is not None
    ):
        raise risk_error("LIQUIDITY_INVALID", 409)
    limits = _limits(policy, proposed=policy.status == "PROPOSED")
    members = await active_members(session, policy.cooperative_id)
    debt, _ = await _positions(session, policy.cooperative_id, policy.denomination, members)
    return await assess(
        session, policy, {m: debt[m] for m in members}, limits["debt"], simulation=simulation
    )


async def review_liquidity(
    session: AsyncSession,
    policy: RiskPolicy,
    simulation: tuple[int, int, Decimal | None] | None = None,
) -> LiquidityReport:
    report, _ = await review_calendar(session, policy, simulation)
    return report


async def check_trade(
    session: AsyncSession,
    cooperative_id: UUID,
    code: str,
    charges: Sequence[Charge],
    *,
    replacing: UUID | None = None,
) -> dict[str, object]:
    await lock_cooperative(session, cooperative_id)
    return await preview_trade(session, cooperative_id, code, charges, replacing=replacing)


async def preview_trade(
    session: AsyncSession,
    cooperative_id: UUID,
    code: str,
    charges: Sequence[Charge],
    *,
    replacing: UUID | None = None,
) -> dict[str, object]:
    """Evaluate gross limits without reserving any headroom. Commands use check_trade."""
    policy = await session.scalar(
        select(RiskPolicy)
        .where(
            RiskPolicy.cooperative_id == cooperative_id,
            RiskPolicy.denomination == code,
            RiskPolicy.status == "ACTIVE",
        )
        .execution_options(populate_existing=True)
    )
    if policy is None:
        raise risk_error("TRADE_LIMITS_REQUIRED", 409)
    limits = approved_limits(policy)
    scale = await session.scalar(
        select(UnitOfMeasure.decimal_scale).where(
            UnitOfMeasure.cooperative_id == cooperative_id,
            UnitOfMeasure.code == code,
            UnitOfMeasure.dimension == "VALUATION",
            UnitOfMeasure.status == "ACTIVE",
        )
    )
    if scale is None:
        raise risk_error("TRADE_UNIT_INVALID", 409)
    for charge in charges:
        ensure_unit_scale(charge.amount, scale)
    groups: dict[UUID, set[UUID]] = {}
    for charge in charges:
        for party in (charge.buyer, charge.supplier):
            if party not in groups:
                group = await related_group(session, cooperative_id, party)
                groups.update({member: group for member in group})
    debt, receivables = await _positions(session, cooperative_id, code, set(groups), replacing)
    decision: dict[str, object] = {
        "policy_id": str(policy.id),
        "terms_hash": policy.terms_hash,
        "unit": code,
    }
    ceilings: dict[UUID, Decimal] = {}
    if "liquidity" in policy.terms_payload:
        report, _ = await assess(
            session,
            policy,
            {c.buyer: debt[c.buyer] for c in charges},
            limits["debt"],
            proposed=tuple(
                Payment(
                    f"~proposal-{index:06}",
                    str(c.buyer),
                    str(c.supplier),
                    c.due.astimezone(UTC).date(),
                    c.amount,
                    False,
                    c.partial_allowed,
                )
                for index, c in enumerate(charges)
                if c.due and c.amount and c.buyer != c.supplier
            ),
        )
        ceilings = {UUID(line.member_id): line.ceiling for line in report.members}
        decision["liquidity"] = {
            "version": VERSION,
            "as_of": report.as_of.isoformat(),
            "decision_hash": payload_hash(
                [
                    [
                        line.member_id,
                        format(line.gross, "f"),
                        format(line.required, "f"),
                        format(line.impact, "f"),
                        format(line.ceiling, "f"),
                        line.reason,
                    ]
                    for line in report.members
                ]
            ),
        }
    with localcontext(prec=80):
        for charge in charges:
            for name, member, totals in (
                ("debt", charge.buyer, debt),
                ("receivables", charge.supplier, receivables),
            ):
                totals[member] += charge.amount
                if totals[member] > limits[name]:
                    raise risk_error(f"TRADE_{name.upper()}_EXCEEDED", 409)
                if sum(totals[m] for m in groups[member]) > limits[f"related_{name}"]:
                    raise risk_error(f"TRADE_RELATED_{name.upper()}_EXCEEDED", 409)
            if ceilings and debt[charge.buyer] > ceilings[charge.buyer]:
                raise risk_error("TRADE_LIQUIDITY_EXCEEDED", 409)
    return decision


async def check_deal(
    session: AsyncSession,
    cooperative_id: UUID,
    terms: dict[str, object],
) -> list[dict[str, object]]:
    rows = terms.get("obligations")
    if not isinstance(rows, list):
        raise risk_error("TRADE_ORDER_INCONSISTENT", 409)
    charges: dict[str, list[Charge]] = defaultdict(list)
    for row in rows:
        unit = await session.get(UnitOfMeasure, UUID(row["unit_id"]))
        if unit is None or unit.cooperative_id != cooperative_id or unit.status != "ACTIVE":
            raise risk_error("TRADE_UNIT_INVALID", 409)
        if unit.dimension == "VALUATION":
            charges[unit.code].append(
                Charge(
                    UUID(row["debtor_member_id"]),
                    UUID(row["creditor_member_id"]),
                    exact_amount(Decimal(row["quantity"])),
                    datetime.fromisoformat(str(row["due_at"])),
                    bool(row["partial_allowed"]),
                )
            )
    return [
        await check_trade(session, cooperative_id, code, items) for code, items in charges.items()
    ]


async def check_group_merge(
    session: AsyncSession, cooperative_id: UUID, members: set[UUID]
) -> None:
    policies = await session.scalars(
        select(RiskPolicy).where(
            RiskPolicy.cooperative_id == cooperative_id,
            RiskPolicy.status == "ACTIVE",
            RiskPolicy.terms_payload.has_key("trade_limits"),
        )
    )
    for policy in policies:
        limits = approved_limits(policy)
        debt, receivables = await _positions(session, cooperative_id, policy.denomination, members)
        with localcontext(prec=80):
            for name, totals in (("debt", debt), ("receivables", receivables)):
                if sum(totals[m] for m in members) > limits[f"related_{name}"]:
                    raise risk_error(f"TRADE_RELATED_{name.upper()}_EXCEEDED", 409)


async def trade_positions(
    session: AsyncSession, cooperatives: list[UUID], member_id: UUID
) -> list[dict[str, str]]:
    """Expose the member's own usage and effective headroom without listing related parties."""
    policies = await session.scalars(
        select(RiskPolicy)
        .where(
            RiskPolicy.cooperative_id.in_(cooperatives),
            RiskPolicy.status == "ACTIVE",
            RiskPolicy.terms_payload.has_key("trade_limits"),
        )
        .order_by(RiskPolicy.cooperative_id, RiskPolicy.denomination)
    )
    output: list[dict[str, str]] = []
    for policy in policies:
        limits = approved_limits(policy)
        group = await related_group(session, policy.cooperative_id, member_id)
        debt, receivables = await _positions(
            session, policy.cooperative_id, policy.denomination, group
        )
        row = {
            "cooperative_id": str(policy.cooperative_id),
            "unit": policy.denomination,
            "policy_id": str(policy.id),
        }
        if "liquidity" in policy.terms_payload:
            report, _ = await assess(session, policy, {member_id: debt[member_id]}, limits["debt"])
            line = report.members[0]
            row.update(
                {
                    "static_debt_limit": format(limits["debt"], "f"),
                    "liquidity_budget": format(line.budget or Decimal(0), "f"),
                    "liquidity_required": format(line.required, "f"),
                    "liquidity_deduction": format(line.deduction, "f"),
                    "liquidity_reason": line.reason,
                    "valid_until": report.valid_until.isoformat() if report.valid_until else "",
                }
            )
            limits["debt"] = line.ceiling
        with localcontext(prec=80):
            for name, totals in (("debt", debt), ("receivables", receivables)):
                used = totals[member_id]
                room = min(
                    limits[name] - used,
                    limits["related_" + name] - sum(totals[key] for key in group),
                )
                row[name] = format(used, "f")
                row[name + "_limit"] = format(limits[name], "f")
                row[name + "_available"] = format(max(room, Decimal(0)), "f")
        output.append(row)
    return output
