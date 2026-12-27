"""Final local indemnities and restoration of already debited share balances."""

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.journal.infrastructure.models import SignedEvent
from cooperative_clearing.modules.risk.application.coverage import coverage_book
from cooperative_clearing.modules.risk.application.premiums import ForecastOrder, funding_plan
from cooperative_clearing.modules.risk.application.reserve_book import (
    INSURANCE,
    ReserveEntry,
    ReserveHold,
    read_book,
)
from cooperative_clearing.modules.risk.domain.insurance import (
    Claim,
    InsuranceRules,
    allocate,
    missing_collateral,
)
from cooperative_clearing.modules.risk.domain.premiums import FundingPlan
from cooperative_clearing.modules.risk.domain.reserve import ZERO, Grant
from cooperative_clearing.modules.risk.domain.types import risk_error
from cooperative_clearing.modules.risk.infrastructure.models import (
    CompensationTransfer,
    ExposureCommitment,
    LiabilityCase,
    ShareAccount,
    ShareContribution,
)
from cooperative_clearing.modules.trust.infrastructure.models import ArbitrationDecision, TrustCase
from cooperative_clearing.shared.domain.errors import DomainError

if TYPE_CHECKING:
    from cooperative_clearing.modules.risk.application.reserve import Pool


@dataclass(frozen=True)
class InsuranceClaim:
    risk_id: UUID
    reference: str
    member_id: UUID
    residual: Decimal
    held: Decimal
    paid: Decimal
    amount: Decimal = ZERO


@dataclass(frozen=True)
class InsuranceReport:
    unit: str
    scale: int
    rules: InsuranceRules | None
    contributions: Decimal
    balance: Decimal
    held: Decimal
    paid: Decimal
    available: Decimal
    allocated: Decimal
    snapshot_hash: str | None
    claims: list[InsuranceClaim]
    deferred: int
    grants: list[Grant]
    holds: list[ReserveHold]
    entries: list[ReserveEntry]
    members: list[str]
    depleted: dict[UUID, Decimal]
    funding: FundingPlan | None = None


async def depleted_balances(
    session: AsyncSession,
    coop: UUID,
    unit: str,
    account_id: UUID | None = None,
) -> dict[UUID, Decimal]:
    accounts = select(ShareAccount.id).where(
        ShareAccount.cooperative_id == coop,
        ShareAccount.denomination == unit,
        ShareAccount.contour.in_(("GUARANTEE", "ROLE")),
    )
    if account_id:
        accounts = accounts.where(ShareAccount.id == account_id)
    debits = (
        select(
            CompensationTransfer.source_account_id,
            SignedEvent.local_sequence,
            -CompensationTransfer.amount,
        )
        .join(SignedEvent, SignedEvent.event_id == CompensationTransfer.accepted_event_id)
        .where(
            CompensationTransfer.source_account_id.in_(accounts),
            CompensationTransfer.status == "SETTLED",
        )
    )
    receipts = (
        select(ShareContribution.account_id, SignedEvent.local_sequence, ShareContribution.amount)
        .join(SignedEvent, SignedEvent.event_id == ShareContribution.event_id)
        .where(ShareContribution.account_id.in_(accounts))
    )
    balances: dict[UUID, list[Decimal]] = defaultdict(list)
    for key, _, change in await session.execute(
        debits.union_all(receipts).order_by(SignedEvent.local_sequence)
    ):
        balances[key].append(change)
    return {key: gap for key, changes in balances.items() if (gap := missing_collateral(changes))}


async def require_uninsured(session: AsyncSession, bond: ExposureCommitment) -> None:
    """A later filing must not restore personal spending after insurance has stepped in."""
    coop = bond.cooperative_id
    unit_ids = await session.scalars(
        select(SignedEvent.payload["unit_id"].astext)
        .where(
            SignedEvent.aggregate_type == INSURANCE,
            SignedEvent.actor_organization_id == coop,
            SignedEvent.payload["terms"]["operation"].astext == "ALLOCATE",
        )
        .distinct()
    )
    for unit_id in unit_ids:
        book = await read_book(session, coop, UUID(unit_id), bond.policy_id, insurance=True)
        if book.covered.get(str(bond.risk_id)):
            raise risk_error("INSURANCE_ALREADY_COVERED", 409)


async def _claims(session: AsyncSession, pool: "Pool") -> tuple[list[InsuranceClaim], int]:
    book = pool.book
    if not book.effective_since:
        return [], 0
    rows = await session.execute(
        select(ExposureCommitment.risk_id, LiabilityCase, SignedEvent.local_sequence)
        .join(LiabilityCase, LiabilityCase.commitment_id == ExposureCommitment.id)
        .join(ShareAccount, ShareAccount.id == ExposureCommitment.account_id)
        .join(SignedEvent, SignedEvent.event_id == LiabilityCase.opened_event_id)
        .where(
            ExposureCommitment.cooperative_id == pool.policy.cooperative_id,
            ShareAccount.denomination == pool.unit.code,
        )
        .order_by(SignedEvent.local_sequence)
    )
    results: list[InsuranceClaim] = []
    deferred = 0
    seen: set[UUID] = set()
    for risk, case, opened in rows:
        if risk in seen:
            continue
        seen.add(risk)
        # Prospective protection only. Registering a second case cannot move the start date.
        if opened <= book.effective_since:
            continue
        try:
            personal = await coverage_book(session, case)
        except DomainError as exc:
            if exc.status_code != 409:
                raise
            deferred += 1
            continue
        if personal.pending or personal.available:
            deferred += 1
            continue
        residual = personal.plan.net - sum(personal.settled.values(), ZERO)
        if residual <= 0:
            continue
        claimant = await session.scalar(
            select(TrustCase.claimant_member_id)
            .join(ArbitrationDecision, ArbitrationDecision.case_id == TrustCase.id)
            .where(ArbitrationDecision.id == personal.decisions[str(case.id)])
        )
        if not claimant or str(claimant) not in pool.active:
            deferred += 1
            continue
        key = str(risk)
        covered = book.covered.get(key, ZERO)
        paid = book.paid_sources.get(key, ZERO)
        if not ZERO <= paid <= covered <= residual:
            raise risk_error("RESERVE_INCONSISTENT", 409)
        results.append(
            InsuranceClaim(risk, case.incident_reference, claimant, residual, covered - paid, paid)
        )
    return results, deferred


async def check_payment(
    session: AsyncSession, pool: "Pool", hold: ReserveHold, rules: InsuranceRules
) -> None:
    book = pool.book
    claims, _ = await _claims(session, pool)
    current = {str(c.risk_id): c for c in claims if c.member_id == hold.member_id}
    terms = book.entries[hold.allocation_id].terms
    sources = next(g.sources for g in terms.grants if g.member_id == str(hold.member_id))
    if any(k not in current or current[k].held < n for k, n in sources.items()):
        raise risk_error("RESERVE_STALE", 409)
    group = pool.group(hold.member_id)
    spent = sum((v for k, v in book.spent.items() if pool.group(k) == group), ZERO)
    if spent > rules.group_limit:
        raise risk_error("RESERVE_STALE", 409)


async def insurance_report(
    session: AsyncSession,
    pool: "Pool",
    *,
    with_funding: bool = True,
    orders: tuple[ForecastOrder, ...] = (),
) -> InsuranceReport:
    with localcontext(prec=80):
        book = pool.book
        rules = book.insurance_rules
        claims, deferred = await _claims(session, pool)
        spent: dict[str, Decimal] = defaultdict(Decimal)
        for member, amount in book.spent.items():
            spent[pool.group(member)] += amount
        free = book.balance - book.held
        available = max(ZERO, free - rules.floor) if rules else ZERO
        grants: list[Grant] = []
        snapshot = None
        co = pool.policy.cooperative_id
        funding = None
        if rules:
            rights = [
                Claim(str(c.risk_id), pool.group(c.member_id), c.residual, c.paid + c.held)
                for c in claims
            ]
            if with_funding:
                funding = await funding_plan(session, pool, rules, rights, spent, deferred, orders)
            requests = [r for c, r in zip(claims, rights, strict=True) if not c.held]
            amounts = allocate(rules, requests, spent, free, pool.unit.decimal_scale)
            claims = [replace(c, amount=amounts.get(str(c.risk_id), ZERO)) for c in claims]
            grouped: dict[str, list[InsuranceClaim]] = defaultdict(list)
            for claim in claims:
                if claim.amount:
                    grouped[str(claim.member_id)].append(claim)
            for member, batch in sorted(grouped.items()):
                sources = {str(c.risk_id): c.amount for c in batch}
                grants.append(
                    Grant(
                        member,
                        pool.group(member),
                        sum((c.residual for c in batch), ZERO),
                        sum((c.paid for c in batch), ZERO),
                        sum(sources.values(), ZERO),
                        sources,
                        "FINAL_RESIDUAL",
                    )
                )
            if grants:
                snapshot = payload_hash(
                    {
                        "policy": pool.policy.terms_hash,
                        "rule": str(book.rule_id),
                        "balance": str(book.balance),
                        "held": str(book.held),
                        "claims": TypeAdapter(list[InsuranceClaim]).dump_python(
                            claims, mode="json"
                        ),
                        "grants": TypeAdapter(list[Grant]).dump_python(grants, mode="json"),
                    }
                )
        return InsuranceReport(
            pool.unit.code,
            pool.unit.decimal_scale,
            rules,
            book.balance + book.paid,
            book.balance,
            book.held,
            book.paid,
            available,
            sum((g.amount for g in grants), ZERO),
            snapshot,
            claims,
            deferred,
            grants,
            list(book.holds.values()),
            list(reversed(book.entries.values())),
            sorted(pool.active),
            await depleted_balances(session, co, pool.unit.code),
            funding,
        )
