"""Counterfactual contribution trials on a closed ring of funded trade payments."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pydantic import Field

from cooperative_clearing.modules.clearing.stress.insurance import (
    LINES,
    Experiment,
    InsuranceState,
    Shock,
    _tape,
)
from cooperative_clearing.modules.risk.domain.premiums import (
    Contributor,
    FundingPlan,
    assess_funding,
    funding_need,
)
from cooperative_clearing.modules.risk.domain.reserve import ZERO

INVOICE = 30
Mode = Literal["NONE", "FLAT", "RISK", "PROTECTED"]


class PremiumExperiment(Experiment):
    cash: int = Field(40, strict=True, ge=0, le=1_000_000)
    income: int = Field(12, strict=True, ge=0, le=1_000_000)
    surge: int = Field(0, strict=True, ge=0, le=1_000_000)
    buffer: int = Field(10, strict=True, ge=0, le=1_000_000)


@dataclass(frozen=True)
class MissedInvoice:
    month: int
    member: int
    cash_before: int
    premium: int
    due: int
    paid: int
    missed: int
    control_missed: int


@dataclass(frozen=True)
class PremiumMonth:
    month: int
    income: int
    cash: int
    rebuilt: int
    premium: int
    personal: int
    indemnity: int
    loss: int
    uncovered: int
    outstanding: int
    depleted: int
    balance: int
    required: int
    exhausted_groups: int
    missed: int
    direct: int
    extra: int
    defaults: int
    arrears: int


@dataclass(frozen=True)
class PremiumTrial:
    mode: Mode
    premium: int
    rebuilt: int
    loss: int
    personal: int
    indemnity: int
    uncovered: int
    outstanding: int
    short_months: int
    above_target_months: int
    direct: int
    extra: int
    defaults: int
    arrears: int
    peak_arrears: int
    first: MissedInvoice | None
    timeline: list[PremiumMonth]


@dataclass(frozen=True)
class PremiumReport:
    experiment: PremiumExperiment
    cases: int
    last_incident: int
    trials: list[PremiumTrial]


def _recent(tape: list[list[Shock]], index: int) -> list[int]:
    losses = [0] * LINES
    for shocks in tape[max(0, index - 6) : index]:
        for s in shocks:
            losses[s.line] += s.loss
    return losses


def _assess(
    state: InsuranceState,
    spec: PremiumExperiment,
    mode: Mode,
    cash: list[int],
    arrears: list[int],
    recent: list[int],
    invoices: list[int],
    reserves: list[int] | None = None,
) -> FundingPlan:
    protected = mode == "PROTECTED"
    people = []
    for i, money in enumerate(cash):
        buffer = reserves[i] if reserves is not None else spec.buffer
        start = i // 4 * 4
        peer_loss = sum(recent[start : start + 4]) - recent[i]
        risk = mode in {"RISK", "PROTECTED"}
        people.append(
            Contributor(
                str(i).zfill(2),
                str(i // 4),
                Decimal(max(0, money - invoices[i] - buffer) if protected else money),
                Decimal(recent[i] // 6) if risk else ZERO,
                Decimal(peer_loss // 18) if risk else ZERO,
                blocked="OVERDUE" if protected and arrears[i] else None,
            )
        )
    return assess_funding(
        spec.rules,
        0,
        Decimal(state.balance),
        ZERO,
        people,
        state.pending,
        state.spent,
        cap_bps=None if protected else 10_000,
        collection_limit=Decimal(0 if mode == "NONE" else spec.premium),
    )


@dataclass(frozen=True)
class TradeMonth:
    premium: int
    missed: int
    direct: int
    extra: int
    defaults: int
    first: MissedInvoice | None


def pay_ring(
    month: int,
    cash: list[int],
    late: list[int],
    invoices: list[int],
    plan: FundingPlan,
    control: list[list[int]],
    *,
    reference: bool,
) -> TradeMonth:
    """Pay oldest debt first. A transfer can fund only the next period."""
    first = None
    paid = []
    missed = []
    direct = extra = defaults = premium = 0
    for i, line in enumerate(plan.members):
        charge = int(line.amount)
        due = invoices[i] + late[i]
        before = cash[i]
        paid_now = min(due, before - charge)
        if not 0 <= paid_now <= before - charge:
            raise AssertionError("unfunded payment")
        direct += min(due, before) - paid_now
        premium += charge
        paid.append(paid_now)
        cash[i] -= paid_now + charge
        # Oldest debts first. Count only the unpaid part of this new invoice once.
        late[i] = due - paid_now
        current = min(invoices[i], late[i])
        missed.append(current)
        baseline = control[month - 1][i] if not reference else current
        extra += max(0, current - baseline)
        defaults += int(current > 0 and not baseline)
        if current > baseline and first is None:
            first = MissedInvoice(month, i + 1, before, charge, due, paid_now, current, baseline)
    if reference:
        control.append(missed)
    # Receiving a payment never finances a deadline in the same month.
    for i in range(LINES):
        cash[(i + 1) % LINES] += paid[i]
    return TradeMonth(premium, sum(missed), direct, extra, defaults, first)


def _trial(
    spec: PremiumExperiment, tape: list[list[Shock]], mode: Mode, control: list[list[int]]
) -> PremiumTrial:
    state = InsuranceState(spec)
    cash = [spec.cash] * LINES
    late = [0] * LINES
    history: list[PremiumMonth] = []
    first = None
    affected: set[int] = set()
    for index, shocks in enumerate(tape):
        month = index + 1
        opening = sum(cash)
        income = rebuilt = 0
        invoices = [INVOICE + (spec.surge if i in affected else 0) for i in range(LINES)]
        for i in range(LINES):
            # Net outside earnings vary by producer. Last month's disruption halves them.
            earned = spec.income * 2 * (1 + i % 4) // 5
            if i in affected:
                earned //= 2
            income += earned
            cash[i] += earned
            if not late[i]:
                refill = state.restore(i, max(0, cash[i] - invoices[i] - spec.buffer))
                rebuilt += refill
                cash[i] -= refill
        plan = _assess(state, spec, mode, cash, late, _recent(tape, index), invoices)
        trade = pay_ring(month, cash, late, invoices, plan, control, reference=mode == "NONE")
        first = first or trade.first
        premium = trade.premium
        if sum(cash) != opening + income - rebuilt - premium or min(cash) < 0:
            raise AssertionError("unbalanced trade ring")
        if mode == "PROTECTED" and trade.direct:
            raise AssertionError("contribution spent protected trade cash")
        affected = {s.line for s in shocks}
        row = state.settle(month, shocks, premium, rebuilt)
        end = funding_need(
            spec.rules, 0, ZERO, (str(i // 4) for i in range(LINES)), state.pending, state.spent
        )
        if row.outstanding != end.outstanding:
            raise AssertionError("unreconciled unpaid claims")
        history.append(
            PremiumMonth(
                month,
                income,
                sum(cash),
                rebuilt,
                premium,
                row.personal,
                row.indemnity,
                row.loss,
                row.cumulative_gap,
                row.outstanding,
                row.depleted,
                row.balance,
                int(end.required),
                end.exhausted_groups,
                trade.missed,
                trade.direct,
                trade.extra,
                trade.defaults,
                sum(late),
            )
        )
    return PremiumTrial(
        mode,
        sum(r.premium for r in history),
        sum(r.rebuilt for r in history),
        sum(r.loss for r in history),
        sum(r.personal for r in history),
        sum(r.indemnity for r in history),
        history[-1].uncovered,
        history[-1].outstanding,
        sum(r.balance < r.required for r in history),
        sum(r.required > spec.rules.target for r in history),
        sum(r.direct for r in history),
        sum(r.extra for r in history),
        sum(r.defaults for r in history),
        sum(late),
        max(r.arrears for r in history),
        first,
        history,
    )


def compare_premiums(spec: PremiumExperiment) -> PremiumReport:
    tape = _tape(spec)
    control: list[list[int]] = []
    modes: tuple[Mode, ...] = ("NONE", "FLAT", "RISK", "PROTECTED")
    return PremiumReport(
        spec,
        sum(map(len, tape)),
        max(i for i, row in enumerate(tape, 1) if row),
        [_trial(spec, tape, mode, control) for mode in modes],
    )
