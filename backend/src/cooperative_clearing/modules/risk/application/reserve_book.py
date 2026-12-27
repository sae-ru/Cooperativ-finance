"""Reconstruct one cooperative's earmarked balance from its local signed journal."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, localcontext
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.risk.domain.adaptive_reserve import ReserveAdjustment
from cooperative_clearing.modules.risk.domain.insurance import InsuranceRules
from cooperative_clearing.modules.risk.domain.reserve import ZERO, Grant, ReserveRules
from cooperative_clearing.modules.risk.domain.types import risk_error

FORMAT = "collective-reserve-v1"
AGGREGATE = "liquidity_reserve"
INSURANCE = "mutual_insurance"
INSURANCE_FORMAT = "mutual-insurance-v1"
Operation = Literal["RULES", "FUND", "ALLOCATE", "PAY", "RELEASE"]


class ReserveTerms(BaseModel):
    operation: Operation
    policy_id: UUID
    policy_hash: str
    rule_id: UUID | None
    rules: ReserveRules | None = None
    insurance_rules: InsuranceRules | None = None
    amount: Decimal = ZERO
    member_id: UUID | None = None
    reference_hash: str | None = None
    allocation_id: UUID | None = None
    snapshot_hash: str | None = None
    adjustment: ReserveAdjustment | None = None
    funding_target: Decimal | None = None
    grants: list[Grant] = Field(default_factory=list)


class ReserveEntry(BaseModel):
    id: UUID
    proposed_at: datetime
    proposer_id: UUID
    proposal_hash: str
    evidence_id: UUID
    proof_hash: str
    terms: ReserveTerms
    status: Literal["PENDING", "APPROVED", "REJECTED"] = "PENDING"
    reviewer_id: UUID | None = None
    decision_evidence_id: UUID | None = None


@dataclass(frozen=True)
class ReserveHold:
    allocation_id: UUID
    member_id: UUID
    amount: Decimal


@dataclass
class ReserveBook:
    entries: dict[UUID, ReserveEntry] = field(default_factory=dict)
    approval_sequence: dict[UUID, int] = field(default_factory=dict)
    users: dict[UUID, UUID] = field(default_factory=dict)
    holds: dict[tuple[UUID, UUID], ReserveHold] = field(default_factory=dict)
    contributed: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    spent: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    covered: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    paid_sources: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    rule_id: UUID | None = None
    rules: ReserveRules | None = None
    insurance_rules: InsuranceRules | None = None
    effective_since: int = 0
    paid: Decimal = ZERO

    @property
    def balance(self) -> Decimal:
        return sum(self.contributed.values(), ZERO) - self.paid

    @property
    def held(self) -> Decimal:
        return sum((h.amount for h in self.holds.values()), ZERO)

    @property
    def available(self) -> Decimal:
        return (
            max(ZERO, self.balance - self.held - self.rules.protected_floor) if self.rules else ZERO
        )

    def held_insurance_rules(self, key: UUID) -> InsuranceRules | None:
        # A policy replacement pauses new allocations. An existing hold is still
        # governed by the rules that authorized it, even before the next vote.
        entry = self.entries.get(key)
        if not entry or entry.status != "APPROVED" or entry.terms.operation != "RULES":
            raise risk_error("RESERVE_INCONSISTENT", 409)
        return entry.terms.insurance_rules

    def apply(self, entry: ReserveEntry, policy_id: UUID) -> None:
        terms = entry.terms
        if terms.operation == "RULES":
            if terms.policy_id == policy_id:
                self.rules = terms.rules
                self.insurance_rules = terms.insurance_rules
                self.rule_id = entry.id
        elif terms.operation == "FUND":
            self.contributed[str(terms.member_id)] += terms.amount
        elif terms.operation == "ALLOCATE":
            if terms.amount != sum((r.amount for r in terms.grants), ZERO):
                raise risk_error("RESERVE_INCONSISTENT", 409)
            for line in terms.grants:
                key = (entry.id, UUID(line.member_id))
                if key in self.holds or line.amount != sum(line.sources.values(), ZERO):
                    raise risk_error("RESERVE_INCONSISTENT", 409)
                self.holds[key] = ReserveHold(*key, line.amount)
                self.spent[line.member_id] += line.amount
                for source, amount in line.sources.items():
                    self.covered[source] += amount
        else:
            if not terms.allocation_id or not terms.member_id:
                raise risk_error("RESERVE_INCONSISTENT", 409)
            hold = self.holds.pop((terms.allocation_id, terms.member_id), None)
            if not hold or hold.amount != terms.amount:
                raise risk_error("RESERVE_INCONSISTENT", 409)
            if terms.operation == "PAY":
                self.paid += hold.amount
            else:
                self.spent[str(hold.member_id)] -= hold.amount
            for line in self.entries[hold.allocation_id].terms.grants:
                if line.member_id == str(hold.member_id):
                    for source, value in line.sources.items():
                        if terms.operation == "PAY":
                            self.paid_sources[source] += value
                        else:
                            self.covered[source] -= value
        if self.balance < self.held:
            raise risk_error("RESERVE_INCONSISTENT", 409)


async def read_book(
    session: AsyncSession, coop: UUID, unit_id: UUID, policy_id: UUID, *, insurance: bool = False
) -> ReserveBook:
    # One unit survives policy replacement. Only a new, explicitly approved set
    # of rules can enable new spending after replacement.
    rows = await session.scalars(
        select(SignedEvent)
        .where(
            SignedEvent.aggregate_type == (INSURANCE if insurance else AGGREGATE),
            SignedEvent.actor_organization_id == coop,
            SignedEvent.payload["unit_id"].astext == str(unit_id),
        )
        .order_by(SignedEvent.local_sequence)
    )
    book = ReserveBook()
    with localcontext(prec=80):
        for event in rows:
            data = event.payload
            if data.get("format") != (INSURANCE_FORMAT if insurance else FORMAT) or data.get(
                "cooperative_id"
            ) != str(coop):
                raise risk_error("RESERVE_INCONSISTENT", 409)
            key = event.aggregate_id
            if event.event_type == "risk.reserve_proposed" and key not in book.entries:
                book.entries[key] = ReserveEntry(
                    id=key,
                    proposed_at=event.occurred_at,
                    proposer_id=event.actor_person_id,
                    proposal_hash=event.event_hash,
                    evidence_id=UUID(str(data["evidence_id"])),
                    proof_hash=str(data["proof_hash"]),
                    terms=ReserveTerms.model_validate(data["terms"]),
                )
                book.users[key] = UUID(str(data["proposer_user_id"]))
            elif event.event_type == "risk.reserve_decided":
                entry = book.entries.get(key)
                if (
                    not entry
                    or entry.status != "PENDING"
                    or entry.proposal_hash != data["proposal_hash"]
                    or entry.proposer_id == event.actor_person_id
                ):
                    raise risk_error("RESERVE_INCONSISTENT", 409)
                entry.reviewer_id = event.actor_person_id
                entry.decision_evidence_id = UUID(str(data["evidence_id"]))
                entry.status = "APPROVED" if data["approve"] is True else "REJECTED"
                if entry.status == "APPROVED":
                    book.approval_sequence[key] = event.local_sequence
                    if entry.terms.operation == "RULES":
                        if insurance != bool(entry.terms.insurance_rules):
                            raise risk_error("RESERVE_INCONSISTENT", 409)
                        if not book.effective_since:
                            book.effective_since = event.local_sequence
                    book.apply(entry, policy_id)
            else:
                raise risk_error("RESERVE_INCONSISTENT", 409)
    return book
