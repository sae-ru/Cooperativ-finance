"""Current amounts for the participant. This is not a committed clearing result."""

from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.service import ClearingService
from cooperative_clearing.modules.clearing.domain.engine import (
    ALGORITHM_VERSION,
    ClearingInputEntry,
)
from cooperative_clearing.modules.clearing.infrastructure.models import ClearingPolicy
from cooperative_clearing.modules.exchange.infrastructure.models import Obligation
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.shared.domain.errors import DomainError


async def participant_settlements(
    session: AsyncSession, rows: list[tuple[Obligation, UnitOfMeasure]]
) -> dict[UUID, dict[str, object]]:
    now = datetime.now(UTC)
    groups: dict[UUID, list[Obligation]] = defaultdict(list)
    units: dict[UUID, UnitOfMeasure] = {}
    for item, unit in rows:
        if unit.dimension == "VALUATION":
            groups[unit.id].append(item)
            units[unit.id] = unit
    if not groups:
        return {}
    policies = {
        policy.valuation_unit_id: policy
        for policy in await session.scalars(
            select(ClearingPolicy).where(
                ClearingPolicy.valuation_unit_id.in_(groups.keys()),
                ClearingPolicy.status == "ACTIVE",
            )
        )
    }
    result: dict[UUID, dict[str, object]] = {}
    for unit_id, items in groups.items():
        unit = units[unit_id]
        policy = policies.get(unit_id)
        if policy is not None and (
            policy.algorithm_version != ALGORITHM_VERSION
            or unit.status != "ACTIVE"
            or policy.cooperative_id != unit.cooperative_id
            or policy.decimal_scale != unit.decimal_scale
            or payload_hash(policy.terms_payload) != policy.terms_hash
        ):
            policy = None
        try:
            entries = await ClearingService.current_entries(
                session, items, unit, now, policy.maximum_per_obligation if policy else None
            )
        except DomainError:
            # A corrupt source blocks that unit's calculation, not access to the dashboard.
            for item in items:
                result[item.id] = {"reason": "REVIEW_REQUIRED", "eligible_amount": "0"}
            continue
        for item, entry in zip(items, entries, strict=True):
            result[item.id] = _summary(item, entry, policy)
    return result


def _summary(
    item: Obligation, entry: ClearingInputEntry, policy: ClearingPolicy | None
) -> dict[str, object]:
    with localcontext(prec=80):
        settled = item.quantity_fulfilled + item.quantity_cleared
        recognized = entry.amount + settled
        remaining = item.quantity_total - settled
        reason = entry.exclusion_reason
        capacity = entry.amount if entry.risk_limit is None else min(entry.amount, entry.risk_limit)
        if remaining == 0:
            reason = "SETTLED"
        elif not reason:
            if not policy:
                reason = "NO_ACTIVE_POLICY"
            elif capacity == 0:
                reason = "RISK_LIMIT_ZERO"
            elif capacity < entry.amount and not item.partial_allowed:
                reason = "FULL_SETTLEMENT_REQUIRED"
            elif capacity < policy.minimum_operation:
                reason = "BELOW_MINIMUM"
        return {
            "recognized": format(recognized, "f"),
            "conditional": format(item.quantity_total - recognized, "f"),
            "settled": format(settled, "f"),
            "outstanding": format(entry.amount, "f"),
            "exposure": format(remaining, "f"),
            "eligible_amount": format(capacity if reason is None else Decimal(0), "f"),
            "reason": reason,
            "limit": format(entry.risk_limit, "f") if entry.risk_limit is not None else None,
            "policy_version": policy.policy_version if policy else None,
        }
