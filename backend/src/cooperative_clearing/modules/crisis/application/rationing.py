"""Bind the issue step, the approved tie-break and the actual allocations to a plan."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.crisis.domain.types import (
    EligibleMember,
    RationFormula,
    RationShare,
    allocate_rations,
    crisis_error,
    quantity,
)
from cooperative_clearing.modules.crisis.infrastructure.models import (
    RationingAllocation,
    RationingPlan,
    RationingRule,
    ReserveSnapshot,
    ReserveTarget,
)
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.domain.crypto import payload_hash

ALGORITHM = "CAPPED_STEPS_V1"


async def distribution_terms(
    session: AsyncSession,
    target: ReserveTarget,
    requested: Decimal | None,
    queue: Sequence[UUID],
    protected: Decimal,
    maximum: Decimal,
) -> dict[str, object]:
    unit = await session.scalar(
        select(UnitOfMeasure)
        .where(
            UnitOfMeasure.cooperative_id == target.cooperative_id,
            UnitOfMeasure.code == target.unit_code,
        )
        .execution_options(populate_existing=True)
    )
    if unit is None or unit.status != "ACTIVE":
        raise crisis_error("RATION_UNIT_NOT_REGISTERED", 409)
    quantum = Decimal(1).scaleb(-unit.decimal_scale)
    step = quantum if requested is None else quantity(requested)
    with localcontext(prec=80):
        if step % quantum or protected % step or maximum % step:
            raise crisis_error("RATION_STEP_INVALID", 422)
    if len(queue) > 10000 or len(set(queue)) != len(queue):
        raise crisis_error("RATION_QUEUE_INVALID", 422)
    return {
        "algorithm": ALGORITHM,
        "unit_id": str(unit.id),
        "decimal_scale": unit.decimal_scale,
        "issue_step": format(step, ".12f"),
        "remainder_queue": [str(item) for item in queue],
    }


@dataclass(frozen=True)
class Calculation:
    shares: tuple[RationShare, ...]
    total: Decimal
    inputs: dict[str, object]
    allocations_hash: str


async def calculate(
    session: AsyncSession,
    rule: RationingRule,
    target: ReserveTarget,
    snapshot: ReserveSnapshot,
    available: Decimal,
    population: list[dict[str, object]],
) -> Calculation:
    terms = rule.terms_payload
    distribution = terms.get("distribution")
    if (
        rule.status != "ACTIVE"
        or target.status != "ACTIVE"
        or payload_hash(terms) != rule.terms_hash
        or not isinstance(distribution, dict)
        or terms["formula"] != rule.formula
        or terms["target_id"] != str(target.id)
        or Decimal(str(terms["protected_minimum"])) != rule.protected_minimum
        or Decimal(str(terms["maximum_per_member"])) != rule.maximum_per_member
        or terms["period_hours"] != rule.period_hours
    ):
        raise crisis_error("RATION_RULE_REAPPROVAL_REQUIRED")
    step = Decimal(distribution["issue_step"])
    queue: list[str] = distribution["remainder_queue"]
    current = await distribution_terms(
        session,
        target,
        step,
        [UUID(item) for item in queue],
        rule.protected_minimum,
        rule.maximum_per_member,
    )
    if current != distribution:
        raise crisis_error("RATION_RULE_REAPPROVAL_REQUIRED")
    eligible = [
        EligibleMember(
            str(item["member_id"]),
            int(str(item["weight"])),
            Decimal(str(item["need"])) if "need" in item else None,
        )
        for item in population
    ]
    shares = allocate_rations(
        eligible=eligible,
        available=available,
        protected_minimum=rule.protected_minimum,
        maximum_per_member=rule.maximum_per_member,
        formula=RationFormula(rule.formula),
        issue_step=step,
        remainder_queue=queue,
    )
    with localcontext(prec=80):
        total = sum((item.quantity for item in shares), Decimal(0))
        residual = available - total
    inputs: dict[str, object] = {
        "rule_id": str(rule.id),
        "rule_terms_hash": rule.terms_hash,
        "eligible_members": population,
        "snapshot_id": str(snapshot.id),
        "snapshot_hash": snapshot.snapshot_hash,
        "available_input": format(available, ".12f"),
        "unallocated": format(residual, ".12f"),
        "algorithm": ALGORITHM,
        "issue_step": format(step, ".12f"),
    }
    outputs = [
        {
            "member_id": item.member_id,
            "weight": item.weight,
            "quantity": format(item.quantity, ".12f"),
        }
        for item in shares
    ]
    return Calculation(
        shares, total, inputs, payload_hash({"input_hash": payload_hash(inputs), "shares": outputs})
    )


async def verify_plan(
    session: AsyncSession,
    rule: RationingRule,
    target: ReserveTarget,
    snapshot: ReserveSnapshot,
    plan: RationingPlan,
) -> None:
    expected = await calculate(
        session, rule, target, snapshot, plan.available_input, plan.eligibility_snapshot
    )
    rows = (
        await session.execute(
            select(
                RationingAllocation.member_id,
                RationingAllocation.weight,
                RationingAllocation.quantity,
            ).where(RationingAllocation.plan_id == plan.id)
        )
    ).all()
    if (
        plan.total_allocated != expected.total
        or plan.eligible_count != len(expected.shares)
        or plan.input_hash != payload_hash(expected.inputs)
        or plan.allocations_hash != expected.allocations_hash
        or len(rows) != len(expected.shares)
        or {str(key): (weight, value) for key, weight, value in rows}
        != {item.member_id: (item.weight, item.quantity) for item in expected.shares}
    ):
        raise crisis_error("RATIONING_PLAN_MISMATCH")
