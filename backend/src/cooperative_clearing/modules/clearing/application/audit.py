"""Read-only consistency checks for historical local previews and settlements."""

from decimal import InvalidOperation
from uuid import UUID

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.records import (
    accounting_documents,
    check_final_records,
    check_preview_rows,
)
from cooperative_clearing.modules.clearing.application.service import ClearingService
from cooperative_clearing.modules.clearing.domain.engine import (
    clearing_error,
    replay_clearing,
)
from cooperative_clearing.modules.clearing.domain.invariants import verify_allocations
from cooperative_clearing.modules.clearing.domain.verifier import verify_proof_payload
from cooperative_clearing.modules.clearing.infrastructure.models import (
    ClearingAccountingExport,
    ClearingCycle,
    ClearingPolicy,
    ClearingProof,
)
from cooperative_clearing.modules.exchange.infrastructure.models import Deal, Obligation
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.shared.core.config import Settings
from cooperative_clearing.shared.domain.errors import DomainError
from cooperative_clearing.shared.infrastructure.database import Database


async def check_local_cycle(
    session: AsyncSession, cycle: ClearingCycle, policy: ClearingPolicy
) -> None:
    snapshot = await ClearingService._snapshot(session, cycle.id)
    source = ClearingService._snapshot_input(snapshot)
    parameters = ClearingService._policy_parameters(policy)
    if payload_hash(policy.terms_payload) != policy.terms_hash or (
        policy.maximum_per_obligation is not None
        and any(entry.risk_limit != policy.maximum_per_obligation for entry in source.entries)
    ):
        raise clearing_error("POLICY_TERMS_MISMATCH", 409)
    plan = replay_clearing(source, parameters)
    if (
        plan.input_hash != cycle.input_hash
        or plan.input_hash != snapshot.input_hash
        or payload_hash(snapshot.ordered_payload) != plan.input_hash
        or plan.parameters_hash != cycle.parameters_hash
        or plan.result_hash != cycle.result_hash
    ):
        raise clearing_error("CLEARING_REPLAY_MISMATCH", 409)
    verify_allocations(source, parameters, plan)
    if cycle.status in {"FINALIZED", "RECONCILED"} or cycle.finalized_event_id:
        proof = await session.scalar(
            select(ClearingProof).where(ClearingProof.cycle_id == cycle.id)
        )
        if proof is None:
            raise clearing_error("CLEARING_PROOF_NOT_FOUND", 409)
        verify_proof_payload(proof.proof_payload)
        rows, statements = await check_final_records(session, cycle, proof)
        expected = ClearingService._statement_specs(cycle, plan, source)
        if expected != [s.statement_payload for s in statements]:
            raise clearing_error("STATEMENT_RECONCILIATION_MISMATCH", 409)
        if cycle.status == "RECONCILED":
            package = await session.scalar(
                select(ClearingAccountingExport).where(
                    ClearingAccountingExport.cycle_id == cycle.id
                )
            )
            if (
                package is None
                or payload_hash(package.export_payload) != package.package_hash
                or package.export_payload.get("proof_hash") != proof.proof_hash
                or package.export_payload.get("documents") != accounting_documents(rows)
                or package.export_payload.get("statement_hashes")
                != [s.statement_hash for s in statements]
            ):
                raise clearing_error("CLEARING_EXPORT_MISMATCH", 409)
    else:
        await check_preview_rows(session, cycle.id, plan.payload())

    # Never infer historical acceptance from the current state of a purchase.
    unproven = [
        UUID(row.obligation_id)
        for row in source.entries
        if row.settlement_basis is None and row.amount > 0
    ]
    if unproven and await session.scalar(
        select(Obligation.id)
        .join(Deal, Deal.id == Obligation.deal_id)
        .where(Obligation.id.in_(unproven), Deal.source_purchase_intent_id.is_not(None))
        .limit(1)
    ):
        raise clearing_error("SETTLEMENT_BASIS_REQUIRED", 409)


async def audit_local_clearing(settings: Settings) -> dict[str, object]:
    database = Database.from_settings(settings)
    reports: list[dict[str, object]] = []
    try:
        async with database.session() as session:
            await session.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            cycles = await session.execute(
                select(ClearingCycle, ClearingPolicy)
                .join(ClearingPolicy, ClearingPolicy.id == ClearingCycle.policy_id)
                .where(
                    or_(
                        ClearingCycle.result_hash.is_not(None),
                        ClearingCycle.preview_event_id.is_not(None),
                        ClearingCycle.finalized_event_id.is_not(None),
                    )
                )
                .order_by(ClearingCycle.id)
            )
            for cycle, policy in cycles:
                outcome = "OK"
                try:
                    await check_local_cycle(session, cycle, policy)
                except DomainError as exc:
                    outcome = exc.code
                except (KeyError, ValueError, TypeError, InvalidOperation):
                    outcome = "CLEARING_DATA_INVALID"
                reports.append(
                    {
                        "cycle_id": str(cycle.id),
                        "status": cycle.status,
                        "algorithm_version": policy.algorithm_version,
                        "outcome": outcome,
                    }
                )
    finally:
        await database.dispose()
    return {
        "scope": "LOCAL_NETTING",
        "checked": len(reports),
        "ok": all(row["outcome"] == "OK" for row in reports),
        "cycles": reports,
    }
