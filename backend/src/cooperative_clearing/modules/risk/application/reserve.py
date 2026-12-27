"""Private reserve statements, independent decisions and confirmed external movements."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cooperative_clearing.modules.clearing.application.payment_calendar import payment_calendar
from cooperative_clearing.modules.clearing.domain.arrears import Arrears, aging
from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.identity.domain.types import Principal, RoleCode
from cooperative_clearing.modules.inventory.application.evidence import (
    RESERVE_EVIDENCE_KIND,
    EvidenceService,
)
from cooperative_clearing.modules.inventory.infrastructure.models import UnitOfMeasure
from cooperative_clearing.modules.journal.domain.assurance import (
    CommandAssurance,
    ExposureCategory,
    ExposureClaim,
    ExposureEffect,
    actor_party,
    member_party,
)
from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.modules.risk.application.common import (
    RiskCommandResult,
    begin_risk_command,
    complete_risk_command,
    risk_role_actor,
)
from cooperative_clearing.modules.risk.application.exposure import lock_cooperative
from cooperative_clearing.modules.risk.application.insurance import check_payment, insurance_report
from cooperative_clearing.modules.risk.application.liquidity import active_members, valuation
from cooperative_clearing.modules.risk.application.receipts import (
    payment_reference,
    unique_movement,
)
from cooperative_clearing.modules.risk.application.reserve_book import (
    AGGREGATE,
    FORMAT,
    INSURANCE,
    INSURANCE_FORMAT,
    Operation,
    ReserveBook,
    ReserveEntry,
    ReserveHold,
    ReserveTerms,
    read_book,
)
from cooperative_clearing.modules.risk.application.service import RiskService
from cooperative_clearing.modules.risk.domain.adaptive_reserve import (
    PortfolioPeak,
    ReserveAdjustment,
    assess_reserve,
    portfolio_peak,
)
from cooperative_clearing.modules.risk.domain.distress import DistressReport, recurring_distress
from cooperative_clearing.modules.risk.domain.insurance import InsuranceRules, units
from cooperative_clearing.modules.risk.domain.reserve import (
    ZERO,
    ReserveRules,
    ReserveTrial,
    related_components,
    suggested_contributions,
)
from cooperative_clearing.modules.risk.domain.reserve_sequence import ReserveSequence, repeat_shock
from cooperative_clearing.modules.risk.domain.types import exact_amount, risk_error
from cooperative_clearing.modules.risk.infrastructure.models import RelatedPartyLink, RiskPolicy
from cooperative_clearing.shared.core.config import Settings


class FundProposal[Rules: (ReserveRules, InsuranceRules)](BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Operation
    evidence_id: UUID
    rules: Rules | None = None
    member_id: UUID | None = None
    amount: Decimal | None = Field(None, gt=0, max_digits=38, decimal_places=12)
    reference: str | None = Field(None, min_length=3, max_length=160)
    snapshot_hash: str | None = Field(None, pattern=r"^sha256:[0-9a-f]{64}$")
    allocation_id: UUID | None = None

    @field_validator("rules", mode="before")
    @classmethod
    def check_wave_count(cls, value: object) -> object:
        if (
            isinstance(value, dict)
            and isinstance(value.get("adaptive"), dict)
            and type(value["adaptive"].get("future_waves")) is not int
        ):
            raise ValueError("An integer number of future waves is required")
        return value

    def draft(self, policy: RiskPolicy, book: ReserveBook) -> ReserveTerms:
        expected = {
            "RULES": {"rules"},
            "FUND": {"member_id", "amount", "reference"},
            "ALLOCATE": {"snapshot_hash"},
            "PAY": {"allocation_id", "member_id", "reference"},
            "RELEASE": {"allocation_id", "member_id"},
        }
        supplied = self.model_dump(exclude_none=True, exclude={"operation", "evidence_id"})
        if supplied.keys() != expected[self.operation]:
            raise risk_error("RESERVE_INVALID")
        digest = payment_reference(self.reference, fund=True) if self.reference else None
        amount = self.amount or ZERO
        if self.allocation_id and self.member_id:
            hold = book.holds.get((self.allocation_id, self.member_id))
            if not hold:
                raise risk_error("RESERVE_STALE", 409)
            amount = hold.amount
        return ReserveTerms(
            operation=self.operation,
            policy_id=policy.id,
            policy_hash=policy.terms_hash,
            rule_id=book.rule_id,
            rules=self.rules if isinstance(self.rules, ReserveRules) else None,
            insurance_rules=self.rules if isinstance(self.rules, InsuranceRules) else None,
            member_id=self.member_id,
            amount=amount,
            reference_hash=digest,
            snapshot_hash=self.snapshot_hash,
            allocation_id=self.allocation_id,
        )


class ReserveProposal(FundProposal[ReserveRules]):
    pass


class InsuranceProposal(FundProposal[InsuranceRules]):
    pass


class ReserveDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: UUID
    approve: bool = Field(strict=True)
    proposal_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class ReserveReport:
    policy_id: UUID
    unit: str
    scale: int
    as_of: datetime
    rules: ReserveRules | None
    horizon_days: int
    contributed: Decimal
    paid: Decimal
    balance: Decimal
    held: Decimal
    available: Decimal
    missing: Decimal
    suggested: dict[str, Decimal]
    contributions: dict[str, Decimal]
    members: list[str]
    holds: list[ReserveHold]
    entries: list[ReserveEntry]
    disputed_or_pending: Decimal
    unconfirmed: Decimal
    trial: ReserveTrial
    snapshot_hash: str | None
    adjustment: ReserveAdjustment | None = None
    outlook: PortfolioPeak | None = None
    sequence: ReserveSequence | None = None
    arrears: Arrears | None = None
    distress: DistressReport | None = None


@dataclass
class Pool:
    policy: RiskPolicy
    unit: UnitOfMeasure
    groups: dict[str, str]
    active: set[str]
    book: ReserveBook

    @classmethod
    async def load(
        cls, session: AsyncSession, policy: RiskPolicy, *, insurance: bool = False
    ) -> "Pool":
        coop = policy.cooperative_id
        if (
            policy.status != "ACTIVE"
            or not policy.approved_event_id
            or policy.terms_hash != payload_hash(policy.terms_payload)
            or policy.terms_payload.get("cooperative_id") != str(coop)
            or policy.terms_payload.get("denomination") != policy.denomination
        ):
            raise risk_error("RESERVE_POLICY_REQUIRED", 409)
        unit = await valuation(session, coop, policy.denomination)
        links = await session.execute(
            select(RelatedPartyLink.member_a_id, RelatedPartyLink.member_b_id).where(
                RelatedPartyLink.cooperative_id == coop, RelatedPartyLink.status == "ACTIVE"
            )
        )
        groups = related_components((str(a), str(b)) for a, b in links)
        active = {str(m) for m in await active_members(session, coop)}
        return cls(
            policy,
            unit,
            groups,
            active,
            await read_book(session, coop, unit.id, policy.id, insurance=insurance),
        )

    async def report(
        self,
        session: AsyncSession,
        stops: set[str],
        *,
        lock: bool = False,
        waves: int = 1,
        refill: Decimal = ZERO,
        freeze: int = 0,
        relapse: int = 0,
        pause_credit: bool = False,
        workout_periods: int = 0,
        credit_bps: int | None = None,
        counter_demand: bool = False,
        cashless: bool = False,
    ) -> ReserveReport:
        book = self.book
        rules = book.rules
        if (
            (waves != 1 and (not stops or not rules or lock))
            or (waves == 1 and (refill or freeze))
            or (
                (
                    relapse
                    or pause_credit
                    or cashless
                    or workout_periods
                    or credit_bps is not None
                    or counter_demand
                )
                and not freeze
            )
            or (workout_periods and not 2 <= workout_periods <= 12)
            or (pause_credit and credit_bps is not None)
        ):
            raise risk_error("RESERVE_SCENARIO_INVALID")
        now = datetime.now(UTC)
        days = rules.horizon_days if rules else 14
        dated, held, unconfirmed = await payment_calendar(
            session, self.unit, now, days, lock=lock, original_dates=True
        )
        # Existing reserve decisions use today's cutoff for already late contracts.
        payments = [replace(p, deadline=max(now.date(), p.deadline)) for p in dated]
        scale = self.unit.decimal_scale
        with localcontext(prec=80):
            trial, adjustment = assess_reserve(
                payments,
                active=self.active,
                groups=self.groups,
                stops=stops,
                rules=rules,
                balance=book.balance,
                held=book.held,
                spent=book.spent,
                covered=book.covered,
                paid_sources=book.paid_sources,
                scale=scale,
            )
            target = (
                adjustment.effective_target if adjustment else (rules.target if rules else ZERO)
            )
            missing = max(ZERO, target - book.balance)
            outlook = None
            if not lock and not adjustment:
                outlook = portfolio_peak(payments, self.active, self.groups)
            sequence = None
            distress = None
            if freeze and rules:
                holds: dict[str, Decimal] = {}
                for hold in book.holds.values():
                    key = str(hold.member_id)
                    holds[key] = holds.get(key, ZERO) + hold.amount
                distress = recurring_distress(
                    dated,
                    start=now.date(),
                    waves=waves,
                    freeze=freeze,
                    relapse=relapse,
                    pause_credit=pause_credit,
                    workout_periods=workout_periods,
                    credit_bps=credit_bps,
                    counter_demand=counter_demand,
                    cashless=cashless,
                    stops=stops,
                    active=self.active,
                    groups=self.groups,
                    rules=rules,
                    target=target,
                    balance=book.balance,
                    holds=holds,
                    spent=book.spent,
                    covered=book.covered,
                    paid_sources=book.paid_sources,
                    scale=scale,
                    refill=refill,
                    peak=adjustment.peak if adjustment else None,
                )
            elif waves > 1 and rules:
                sequence = repeat_shock(
                    payments,
                    trial,
                    adjustment,
                    count=waves,
                    refill=refill,
                    rules=rules,
                    active=self.active,
                    groups=self.groups,
                    balance=book.balance,
                    held=book.held,
                    spent=book.spent,
                    scale=scale,
                )
            snapshot = None
            if not stops and trial.allocated and trial.secondary_after < trial.secondary_before:
                snapshot = payload_hash(
                    {
                        "format": "reserve-allocation-v1",
                        **(
                            {
                                "adjustment": TypeAdapter(ReserveAdjustment).dump_python(
                                    adjustment, mode="json"
                                )
                            }
                            if adjustment
                            else {}
                        ),
                        "policy": self.policy.terms_hash,
                        "rules": str(book.rule_id),
                        "date": now.date().isoformat(),
                        "unit_id": str(self.unit.id),
                        "scale": scale,
                        "groups": self.groups,
                        "members": sorted(self.active),
                        "balance": str(book.balance),
                        "held": str(book.held),
                        "paid": str(book.paid),
                        "payments": TypeAdapter(list[Payment]).dump_python(payments, mode="json"),
                        "trial": TypeAdapter(ReserveTrial).dump_python(trial, mode="json"),
                    }
                )
            return ReserveReport(
                self.policy.id,
                self.unit.code,
                scale,
                now,
                rules,
                days,
                sum(book.contributed.values(), ZERO),
                book.paid,
                book.balance,
                book.held,
                book.available,
                missing,
                suggested_contributions(self.active, book.contributed, missing, scale),
                dict(book.contributed),
                sorted(self.active),
                list(book.holds.values()),
                list(reversed(book.entries.values())),
                held,
                unconfirmed,
                trial,
                snapshot,
                adjustment,
                outlook,
                sequence,
                aging(dated, now.date(), days) if not lock else None,
                distress,
            )

    def group(self, member: UUID | str) -> str:
        return self.groups.get(str(member), str(member))

    async def validate(
        self, session: AsyncSession, terms: ReserveTerms, actor: UUID, *, entry: ReserveEntry | None
    ) -> None:
        book = self.book
        op = terms.operation
        if op in ("RULES", "FUND", "ALLOCATE"):
            if (
                terms.policy_id != self.policy.id
                or terms.policy_hash != self.policy.terms_hash
                or terms.rule_id != book.rule_id
            ):
                raise risk_error("RESERVE_STALE", 409)
            if op != "RULES" and not (book.rules or book.insurance_rules):
                raise risk_error("RESERVE_RULES_REQUIRED", 409)
        if op == "RULES" and terms.insurance_rules:
            terms.insurance_rules.validate_unit(self.unit.decimal_scale)
            if terms.insurance_rules.target < book.balance or book.holds:
                raise risk_error("INSURANCE_INVALID", 409)
        if op == "RULES" and terms.rules:
            terms.rules.validate(self.unit.decimal_scale)
            if terms.rules.maximum_target < book.balance:
                raise risk_error("RESERVE_INVALID")
        if op == "FUND" and book.insurance_rules:
            units(terms.amount, self.unit.decimal_scale)
            if str(terms.member_id) not in self.active:
                raise risk_error("MEMBER_NOT_ELIGIBLE", 409)
            if book.balance + terms.amount > book.insurance_rules.target:
                raise risk_error("RESERVE_TARGET", 409)
        if op == "FUND" and book.rules:
            amount = exact_amount(terms.amount)
            if str(terms.member_id) not in self.active:
                raise risk_error("MEMBER_NOT_ELIGIBLE", 409)
            if amount != amount.quantize(Decimal(1).scaleb(-self.unit.decimal_scale)):
                raise risk_error("RESERVE_INVALID")
            target = book.rules.target
            if book.rules.adaptive:
                assessment = (await self.report(session, set(), lock=True)).adjustment
                if not assessment:
                    raise risk_error("RESERVE_INCONSISTENT", 409)
                target = assessment.effective_target
                if entry and terms.funding_target != target:
                    raise risk_error("RESERVE_STALE", 409)
                terms.funding_target = target
            if book.balance + amount > target:
                raise risk_error("RESERVE_TARGET", 409)
        if op == "ALLOCATE" and book.insurance_rules:
            allocation = await insurance_report(session, self, with_funding=False)
            if not allocation.snapshot_hash or allocation.snapshot_hash != terms.snapshot_hash:
                raise risk_error("RESERVE_STALE", 409)
            if entry and (
                terms.grants != allocation.grants or terms.amount != allocation.allocated
            ):
                raise risk_error("RESERVE_STALE", 409)
            terms.grants = allocation.grants
            terms.amount = allocation.allocated
        elif op == "ALLOCATE":
            report = await self.report(session, set(), lock=True)
            if not report.snapshot_hash or terms.snapshot_hash != report.snapshot_hash:
                raise risk_error("RESERVE_STALE", 409)
            lines = [r for r in report.trial.grants if r.amount]
            if entry and (
                terms.grants != lines
                or terms.amount != report.trial.allocated
                or terms.adjustment != report.adjustment
            ):
                raise risk_error("RESERVE_STALE", 409)
            terms.adjustment = report.adjustment
            terms.grants = lines
            terms.amount = report.trial.allocated
        if op in ("PAY", "RELEASE") and terms.member_id and terms.allocation_id:
            hold = book.holds.get((terms.allocation_id, terms.member_id))
            if not hold or terms.amount != hold.amount:
                raise risk_error("RESERVE_STALE", 409)
            if op == "PAY":
                rule_id = book.entries[hold.allocation_id].terms.rule_id
                if not rule_id:
                    raise risk_error("RESERVE_INCONSISTENT", 409)
                rules = book.held_insurance_rules(rule_id)
                if rules:
                    await check_payment(session, self, hold, rules)
            if not entry and any(
                e.status == "PENDING"
                and e.terms.allocation_id == hold.allocation_id
                and e.terms.member_id == hold.member_id
                for e in book.entries.values()
            ):
                raise risk_error("RESERVE_PENDING", 409)
        parties = {self.group(r.member_id) for r in terms.grants}
        if terms.member_id:
            parties.add(self.group(terms.member_id))
        if self.group(actor) in parties or (entry and self.group(entry.proposer_id) in parties):
            raise risk_error("RESERVE_CONFLICT", 403)


async def reserve_command(
    session: AsyncSession,
    settings: Settings,
    principal: Principal,
    policy_id: UUID,
    payload: ReserveProposal | InsuranceProposal | ReserveDecision,
    proposal_id: UUID | None,
    idempotency_key: str,
    request_id: UUID | None,
    *,
    insurance: bool = False,
) -> RiskCommandResult:
    decision = isinstance(payload, ReserveDecision)
    if not decision and insurance != isinstance(payload, InsuranceProposal):
        raise risk_error("INSURANCE_INVALID")
    aggregate = INSURANCE if insurance else AGGREGATE
    role = RoleCode.RISK_ADMIN if decision else RoleCode.COOPERATIVE_ADMIN
    policy = await session.get(RiskPolicy, policy_id)
    if not any(g.role == role and g.cooperative_id is not None for g in principal.roles):
        raise risk_error("AUTHORIZATION_DENIED", 403)
    if policy is None or not any(
        g.role == role and g.cooperative_id == policy.cooperative_id for g in principal.roles
    ):
        raise risk_error("POLICY_NOT_FOUND", 404)
    coop = policy.cooperative_id
    scoped = replace(principal, roles=tuple(g for g in principal.roles if g.cooperative_id == coop))
    actor = risk_role_actor(scoped, coop, {role})
    action = "RISK_RESERVE_DECIDE" if decision else "RISK_RESERVE_PROPOSE"
    if insurance:
        action = "RISK_INSURANCE_DECIDE" if decision else "RISK_INSURANCE_PROPOSE"
    command = payload.model_dump(mode="json")
    # Preserve the original request fingerprint on retries of fixed rules.
    if isinstance(payload, ReserveProposal) and payload.rules and not payload.rules.adaptive:
        command["rules"].pop("adaptive", None)
    record, replay = await begin_risk_command(
        session,
        principal,
        action,
        idempotency_key,
        {
            "policy_id": str(policy_id),
            "proposal_id": str(proposal_id),
            "command": command,
        },
    )
    if replay:
        return replay
    await lock_cooperative(session, coop)
    await session.refresh(policy)
    pool = await Pool.load(session, policy, insurance=insurance)
    if str(actor.person_id) not in pool.active:
        raise risk_error("MEMBER_NOT_ELIGIBLE", 409)
    evidence = await EvidenceService.require_ready(
        session, coop, [payload.evidence_id], required=True
    )
    if (
        evidence[0].kind != RESERVE_EVIDENCE_KIND
        or evidence[0].created_by_user_id != principal.user_id
    ):
        raise risk_error("RESERVE_EVIDENCE", 403)
    proof = evidence[0].expected_sha256
    key = proposal_id or uuid4()
    details: dict[str, object] = {
        "format": INSURANCE_FORMAT if insurance else FORMAT,
        "unit": pool.unit.code,
        "scale": pool.unit.decimal_scale,
        "cooperative_id": str(coop),
        "unit_id": str(pool.unit.id),
        "policy_id": str(policy.id),
        "evidence_id": str(payload.evidence_id),
        "proof_hash": proof,
    }
    with localcontext(prec=80):
        if isinstance(payload, (ReserveProposal, InsuranceProposal)):
            terms = payload.draft(policy, pool.book)
            await pool.validate(session, terms, actor.person_id, entry=None)
            if terms.reference_hash:
                await unique_movement(session, coop, terms.reference_hash, proof)
            details.update(
                terms=terms.model_dump(
                    mode="json", exclude=set() if insurance else {"insurance_rules"}
                ),
                proposer_user_id=str(principal.user_id),
            )
            effect = ExposureEffect.REQUEST
        else:
            entry = pool.book.entries.get(key)
            if (
                not entry
                or entry.status != "PENDING"
                or entry.proposal_hash != payload.proposal_hash
            ):
                raise risk_error("RESERVE_STALE", 409)
            if (
                pool.book.users[key] == principal.user_id
                or pool.group(entry.proposer_id) == pool.group(actor.person_id)
                or entry.proof_hash == proof
            ):
                raise risk_error("RESERVE_CONFLICT", 403)
            terms = entry.terms
            details.update(proposal_hash=entry.proposal_hash, approve=payload.approve)
            effect = ExposureEffect.REJECT
            if payload.approve:
                await pool.validate(session, terms, actor.person_id, entry=entry)
                effect = {
                    "RULES": ExposureEffect.APPROVE,
                    "FUND": ExposureEffect.CREATE,
                    "ALLOCATE": ExposureEffect.RESERVE,
                    "PAY": ExposureEffect.TRANSFER,
                    "RELEASE": ExposureEffect.RELEASE,
                }[terms.operation]
    evidence_refs = tuple(RiskService._evidence_payload(evidence))
    signer = member_party(actor.person_id, actor.role_assignment_id)
    event = await RiskService(settings).journal.append(
        session,
        event_type="risk.reserve_decided" if decision else "risk.reserve_proposed",
        aggregate_type=aggregate,
        aggregate_id=key,
        aggregate_version=2 if decision else 1,
        actor=actor,
        payload=details,
        assurance=CommandAssurance(
            on_behalf_of=actor_party(actor),
            exposure=ExposureClaim(
                category=ExposureCategory.LIQUIDITY,
                effect=effect,
                subject_type=aggregate,
                subject_id=key,
                amount=terms.amount or None,
                unit=pool.unit.code if terms.amount else None,
                basis_refs=(terms.policy_hash,),
            ),
            next_responsible=(actor_party(actor),),
            evidence_refs=evidence_refs,
            attesters=() if decision else (signer,),
            approvers=(signer,) if decision else (),
        ),
    )
    RiskService._link_evidence(session, evidence, event.event_id, aggregate, key)
    await RiskService._audit(
        session, principal, coop, action, aggregate, key, event.event_id, request_id
    )
    return complete_risk_command(record, event.event_id, key)
