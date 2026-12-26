"""Compare persisted projections with verified clearing amounts, without writing them."""

from collections import defaultdict
from decimal import Decimal, localcontext
from typing import cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.domain.engine import (
    CALCULATION_PRECISION,
    clearing_error,
    decimal_string,
)
from cooperative_clearing.modules.clearing.infrastructure.models import (
    ClearingCycle,
    ClearingEntry,
    ClearingPosition,
    ClearingProof,
    ClearingStatement,
)
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent


async def check_preview_rows(
    session: AsyncSession, cycle_id: UUID, verified_result: dict[str, object]
) -> list[ClearingEntry]:
    rows = list(
        await session.scalars(
            select(ClearingEntry)
            .where(ClearingEntry.cycle_id == cycle_id)
            .order_by(ClearingEntry.obligation_id)
            .execution_options(populate_existing=True)
        )
    )
    expected = cast(list[dict[str, object]], verified_result["entries"])
    actual = [
        {
            "obligation_id": str(item.obligation_id),
            "debtor_member_id": str(item.debtor_member_id),
            "creditor_member_id": str(item.creditor_member_id),
            "unit_id": str(item.unit_id),
            "obligation_version": item.obligation_version,
            "amount_before": decimal_string(item.amount_before),
            "cleared_amount": decimal_string(item.cleared_amount),
            "amount_after": decimal_string(item.amount_after),
            "inclusion_status": item.inclusion_status,
            "exclusion_reason": item.exclusion_reason,
            "allocations": item.allocations,
        }
        for item in rows
    ]
    if actual != sorted(expected, key=lambda row: str(row["obligation_id"])):
        raise clearing_error("CLEARING_ENTRY_MISMATCH", 409)
    positions = list(
        await session.scalars(
            select(ClearingPosition)
            .where(ClearingPosition.cycle_id == cycle_id)
            .execution_options(populate_existing=True)
        )
    )
    with localcontext(prec=CALCULATION_PRECISION):
        sums: dict[tuple[UUID, UUID], list[Decimal]] = defaultdict(lambda: [Decimal(0)] * 4)
        for item in rows:
            incoming = sums[item.creditor_member_id, item.unit_id]
            outgoing = sums[item.debtor_member_id, item.unit_id]
            incoming[0] += item.amount_before
            incoming[1] += item.amount_after
            outgoing[2] += item.amount_before
            outgoing[3] += item.amount_after
        for p in positions:
            if (
                sums.pop((p.member_id, p.unit_id), None)
                != [p.incoming_before, p.incoming_after, p.outgoing_before, p.outgoing_after]
                or p.incoming_cleared != p.incoming_before - p.incoming_after
                or p.outgoing_cleared != p.outgoing_before - p.outgoing_after
                or p.net_before != p.incoming_before - p.outgoing_before
                or p.net_after != p.incoming_after - p.outgoing_after
                or p.net_before != p.net_after
            ):
                raise clearing_error("CLEARING_POSITION_MISMATCH", 409)
        if sums:
            raise clearing_error("CLEARING_POSITION_MISMATCH", 409)
    return rows


def accounting_documents(entries: list[ClearingEntry]) -> list[dict[str, str]]:
    return [
        {
            "obligation_id": str(item.obligation_id),
            "unit_id": str(item.unit_id),
            "amount_before": decimal_string(item.amount_before),
            "cleared_amount": decimal_string(item.cleared_amount),
            "amount_after": decimal_string(item.amount_after),
        }
        for item in entries
        if item.cleared_amount > 0
    ]


async def check_final_records(
    session: AsyncSession, cycle: ClearingCycle, proof: ClearingProof
) -> tuple[list[ClearingEntry], list[ClearingStatement]]:
    """The proof must already have passed verify_proof_payload."""
    body = proof.proof_payload
    final = await session.get(SignedEvent, proof.finalized_event_id)
    if (
        proof.proof_hash != body["proof_hash"]
        or str(cycle.id) != body["cycle_id"]
        or cycle.input_hash != body["input_hash"]
        or cycle.parameters_hash != body["parameters_hash"]
        or cycle.result_hash != body["result_hash"]
        or cycle.finalized_event_id != proof.finalized_event_id
        or final is None
        or final.event_type != "clearing.cycle_finalized"
        or final.aggregate_id != cycle.id
        or final.event_hash != proof.node_event_hash
        or final.payload.get("proof_hash") != proof.proof_hash
    ):
        raise clearing_error("CLEARING_FINAL_RECORD_MISMATCH", 409)
    entries = await check_preview_rows(session, cycle.id, cast(dict[str, object], body["result"]))
    statements = list(
        await session.scalars(
            select(ClearingStatement)
            .where(ClearingStatement.cycle_id == cycle.id)
            .order_by(ClearingStatement.member_id, ClearingStatement.unit_id)
        )
    )
    if [s.statement_hash for s in statements] != body.get("statement_hashes") or any(
        payload_hash(s.statement_payload) != s.statement_hash
        or s.statement_payload.get("member_id") != str(s.member_id)
        or s.statement_payload.get("unit_id") != str(s.unit_id)
        or s.statement_payload.get("cycle_id") != str(cycle.id)
        or s.statement_payload.get("result_hash") != cycle.result_hash
        for s in statements
    ):
        raise clearing_error("STATEMENT_RECONCILIATION_MISMATCH", 409)
    events = list(
        await session.scalars(
            select(SignedEvent)
            .where(
                SignedEvent.event_type == "obligations.obligation_cleared",
                SignedEvent.payload["cycle_id"].astext == str(cycle.id),
            )
            .order_by(SignedEvent.aggregate_id)
        )
    )
    links = [{"obligation_id": str(e.aggregate_id), "event_id": str(e.event_id)} for e in events]
    paid = [row for row in entries if row.cleared_amount > 0]
    if len(paid) != len(events) or links != final.payload.get("obligation_events"):
        raise clearing_error("CLEARING_EVENT_MISMATCH", 409)
    for row, event in zip(paid, events, strict=True):
        if (
            row.obligation_id != event.aggregate_id
            or row.obligation_version + 1 != event.aggregate_version
            or event.payload.get("obligation_id") != str(row.obligation_id)
            or event.payload.get("amount_before") != decimal_string(row.amount_before)
            or event.payload.get("cleared_amount") != decimal_string(row.cleared_amount)
            or event.payload.get("amount_after") != decimal_string(row.amount_after)
            or event.payload.get("result_hash") != cycle.result_hash
        ):
            raise clearing_error("CLEARING_EVENT_MISMATCH", 409)
    return entries, statements
