"""Paired monthly insurance trials. No real counterparties or journal operations."""

from dataclasses import dataclass, replace
from decimal import Decimal
from random import Random
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cooperative_clearing.modules.risk.domain.insurance import Claim, InsuranceRules, allocate
from cooperative_clearing.modules.risk.domain.loss_coverage import (
    Layer,
    LossSource,
    compare_coverage,
)
from cooperative_clearing.modules.risk.domain.reserve import _split
from cooperative_clearing.modules.risk.domain.types import FaultClass

LIMITS = {"role": 50, "debtor": 45, "surety": 65}
LINES = 12


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    months: int = Field(60, strict=True, ge=12, le=120)
    seed: int = Field(42, strict=True, ge=0, lt=2**32)
    linked: bool = Field(True, strict=True)
    carry_claims: bool = Field(True, strict=True)
    initial: int = Field(480, strict=True, ge=0)
    premium: int = Field(65, strict=True, ge=0, le=1_000_000)
    refill: int = Field(14, strict=True, ge=0, le=1_000_000)
    rules: InsuranceRules = InsuranceRules(
        target=Decimal(600),
        floor=Decimal(60),
        deductible=Decimal(10),
        share_bps=8000,
        claim_limit=Decimal(90),
        group_limit=Decimal(3000),
    )

    @model_validator(mode="after")
    def check_units(self) -> Self:
        limits = self.rules
        for v in (
            limits.target,
            limits.floor,
            limits.deductible,
            limits.claim_limit,
            limits.group_limit,
        ):
            if v != int(v) or v > 1_000_000:
                raise ValueError("Use whole units up to one million")
        if self.initial > limits.target:
            raise ValueError("Initial fund exceeds target")
        return self


@dataclass(frozen=True)
class Shock:
    line: int
    loss: int
    attributed: int
    force: bool


@dataclass(frozen=True)
class InsuranceMonth:
    month: int
    cases: int
    loss: int
    personal: int
    requested: int
    indemnity: int
    uncovered: int
    premium: int
    rebuilt: int
    balance: int
    depleted: int
    prior_paid: int
    outstanding: int
    cumulative_gap: int


@dataclass(frozen=True)
class InsuranceOutcome:
    insurance: bool
    restoration: bool
    cases: int
    loss: int
    personal: int
    indemnity: int
    uncovered: int
    worst_gap: int
    short_months: int
    premium: int
    rebuilt: int
    ending_balance: int
    depleted: int
    recovery_month: int | None
    prior_paid: int
    outstanding: int


@dataclass(frozen=True)
class SeriesReport:
    experiment: Experiment
    last_incident: int
    comparisons: list[InsuranceOutcome]
    timeline: list[InsuranceMonth]


def _tape(spec: Experiment) -> list[list[Shock]]:
    # A common input supplier affects four lines. Losses recur with a lag of one and two
    # months. The same primary incidents survive toggling the network on or off.
    rng = Random(spec.seed)
    end = spec.months - min(12, spec.months // 4)
    rows: list[dict[int, Shock]] = [{} for _ in range(spec.months)]
    for index in range(end):
        line = rng.randrange(LINES)
        if rng.randrange(4) or index == end - 1:
            rows[index][line] = Shock(line, rng.randint(65, 220), rng.randint(0, 75), False)
    if spec.linked:
        for start in range(1, end, 6):
            first = 4 * rng.randrange(3)
            for lag, count in enumerate((4, 3, 2)):
                if start + lag >= end:
                    break
                for offset in range(count):
                    line = first + offset
                    shock = Shock(line, rng.randint(140, 250), rng.randint(0, 50), lag == 0)
                    row = rows[start + lag]
                    # One adjudicated loss per affected line and month.
                    if line in row:
                        shock = Shock(
                            line, shock.loss + row[line].loss, shock.attributed, shock.force
                        )
                    row[line] = shock
    return [list(row.values()) for row in rows]


def _personal(shock: Shock, stock: dict[str, int]) -> int:
    fault = FaultClass.FORCE_MAJEURE if shock.force else FaultClass.NEGLIGENCE
    sources = [
        LossSource(
            k,
            Layer(k.upper()),
            Decimal(n),
            fault=fault,
            role_loss=Decimal(shock.attributed) if k == "role" else None,
        )
        for k, n in stock.items()
    ]
    result = compare_coverage(Decimal(shock.loss), sources, scale=0).scenarios[0]
    for key, amount in result.amounts.items():
        stock[key] -= int(amount)
        if stock[key] < 0:
            raise AssertionError("negative collateral")
    return int(result.uncovered)


class InsuranceState:
    """Identical stocks, claims, holds and settlement rules for both experiments."""

    def __init__(self, spec: Experiment, *, insurance: bool = True) -> None:
        self.spec = spec
        self.insurance = insurance
        self.balance = spec.initial if insurance else 0
        self.stock = [LIMITS.copy() for _ in range(LINES)]
        self.spent: dict[str, Decimal] = {}
        self.pending: list[Claim] = []
        self.depleted = self.cumulative_gap = 0

    def restore(self, index: int, available: int) -> int:
        line = self.stock[index]
        needed = {key: cap - line[key] for key, cap in LIMITS.items()}
        amounts = _split(needed, min(available, self.spec.refill))
        for key, amount in amounts.items():
            line[key] += amount
        return sum(amounts.values())

    def settle(self, month: int, shocks: list[Shock], premium: int, rebuilt: int) -> InsuranceMonth:
        spec, insurance = self.spec, self.insurance
        self.balance += premium
        if not 0 <= self.balance <= spec.rules.target:
            raise AssertionError("fund outside approved range")
        loss = sum(s.loss for s in shocks)
        claims = [
            Claim(f"{month}-{s.line}", str(s.line // 4), Decimal(_personal(s, self.stock[s.line])))
            for s in shocks
        ]
        residual = sum(int(c.residual) for c in claims)
        requested = indemnity = prior_paid = 0
        batch = self.pending + claims
        if insurance and batch:
            gross = sum((c.residual for c in batch), Decimal(0))
            due = allocate(spec.rules, batch, self.spent, spec.rules.floor + gross, 0)
            grants = allocate(spec.rules, batch, self.spent, Decimal(self.balance), 0)
            prior_paid = sum(int(grants[c.risk]) for c in self.pending)
            for claim in batch:
                group = claim.group
                self.spent[group] = self.spent.get(group, Decimal(0)) + grants[claim.risk]
                if self.spent[group] > spec.rules.group_limit:
                    raise AssertionError("group limit exceeded")
            requested = sum(map(int, due.values()))
            indemnity = sum(map(int, grants.values()))
            if not 0 <= indemnity <= min(requested, max(0, self.balance - int(spec.rules.floor))):
                raise AssertionError("overspent mutual fund")
            self.balance -= indemnity
            self.pending = []
            if spec.carry_claims and requested > indemnity:
                # Preserve the original net loss, not just the unpaid tail. Otherwise
                # the same claim could be charged the deductible in every month.
                self.pending = [
                    replace(c, covered=c.covered + grants[c.risk])
                    for c in batch
                    if self.spent[c.group] < spec.rules.group_limit
                    and c.covered + grants[c.risk] < c.entitlement(spec.rules, 0)
                ]
        outstanding = requested - indemnity if spec.carry_claims else 0
        self.cumulative_gap += residual - indemnity
        if not 0 <= outstanding <= self.cumulative_gap or not 0 <= prior_paid <= indemnity:
            raise AssertionError("repeated claim exceeded the remaining shortfall")
        depleted = sum(sum(LIMITS.values()) - sum(s.values()) for s in self.stock)
        previous = self.depleted
        if depleted != previous + loss - residual - rebuilt:
            raise AssertionError("unfunded collateral")
        self.depleted = depleted
        return InsuranceMonth(
            month,
            len(shocks),
            loss,
            loss - residual,
            requested,
            indemnity,
            residual - indemnity + prior_paid,
            premium,
            rebuilt,
            self.balance,
            depleted,
            prior_paid,
            outstanding,
            self.cumulative_gap,
        )


def _run(
    spec: Experiment, tape: list[list[Shock]], last: int, insurance: bool, restoration: bool
) -> tuple[InsuranceOutcome, list[InsuranceMonth]]:
    state = InsuranceState(spec, insurance=insurance)
    history: list[InsuranceMonth] = []
    recovery = None
    for month, shocks in enumerate(tape, 1):
        premium = (
            min(spec.premium, int(spec.rules.target) - state.balance)
            if insurance and month > 1
            else 0
        )
        rebuilt = 0
        if restoration and month > 1:
            rebuilt = sum(state.restore(i, spec.refill) for i in range(LINES))
        row = state.settle(month, shocks, premium, rebuilt)
        history.append(row)
        if (
            month >= last
            and recovery is None
            and not row.depleted
            and not row.outstanding
            and (not insurance or row.balance == spec.rules.target)
        ):
            recovery = month
    summary = InsuranceOutcome(
        insurance,
        restoration,
        sum(m.cases for m in history),
        sum(m.loss for m in history),
        sum(m.personal for m in history),
        sum(m.indemnity for m in history),
        state.cumulative_gap,
        max(m.uncovered for m in history),
        sum(m.requested > m.indemnity for m in history),
        sum(m.premium for m in history),
        sum(m.rebuilt for m in history),
        state.balance,
        history[-1].depleted,
        recovery,
        sum(m.prior_paid for m in history),
        history[-1].outstanding,
    )
    if (
        summary.loss != summary.personal + summary.indemnity + summary.uncovered
        or summary.ending_balance + summary.indemnity
        != (spec.initial if insurance else 0) + summary.premium
    ):
        raise AssertionError("unreconciled insurance series")
    return summary, history


def simulate(spec: Experiment) -> SeriesReport:
    tape = _tape(spec)
    last = max(i for i, shocks in enumerate(tape, 1) if shocks)
    trials = [
        _run(spec, tape, last, insured, restore)
        for restore in (False, True)
        for insured in (False, True)
    ]
    return SeriesReport(spec, last, [result for result, _ in trials], trials[-1][1])
