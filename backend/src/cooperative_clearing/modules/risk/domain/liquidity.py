"""Liquidity needed by deadline and spillovers under a single payer failure."""

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from itertools import groupby

from cooperative_clearing.modules.clearing.domain.early_warning import Payment, trace_payments
from cooperative_clearing.modules.risk.domain.types import risk_error

ZERO = Decimal(0)
VERSION = "LIQUIDITY_V1"


@dataclass(frozen=True, slots=True)
class LiquidityLine:
    member_id: str
    gross: Decimal
    due: Decimal
    delayed: Decimal
    opening: Decimal
    stressed: Decimal
    required: Decimal
    impact: Decimal
    affected: int
    deduction: Decimal
    budget: Decimal | None
    ceiling: Decimal
    available: Decimal
    excess: Decimal
    reason: str


def liquidity_lines(
    payments: list[Payment],
    gross: dict[str, Decimal],
    budgets: dict[str, Decimal],
    *,
    debt_limit: Decimal,
    weight_bps: int,
    scale: int,
    expired: bool = False,
    proposed: tuple[Payment, ...] = (),
    workout_limits: dict[str, int] | None = None,
) -> list[LiquidityLine]:
    """Only members in gross are assessed. The entire book transmits each shock."""
    exceptions = workout_limits or {}
    if (
        any(not 0 <= bps < 10000 for bps in exceptions.values())
        or not 0 <= scale <= 12
        or not 0 < weight_bps <= 10000
        or not debt_limit.is_finite()
        or debt_limit < ZERO
    ):
        raise risk_error("LIQUIDITY_INVALID")
    if any(not v.is_finite() or v < ZERO for v in (*gross.values(), *budgets.values())):
        raise risk_error("LIQUIDITY_INVALID")
    with localcontext(prec=80):
        step = Decimal(1).scaleb(-scale)
        # Structural effect at equal assumptions: first restore all payers, then
        # stop exactly one. Today's delays must not be charged to every payer.
        reference = [replace(p, delayed=False) for p in payments]
        trace_payments(reference, buffer=ZERO)  # validate even an empty/creditor-only review
        projected = [*reference, *proposed]
        new_payers = {p.payer for p in proposed}
        due: dict[str, Decimal] = defaultdict(Decimal)
        late: dict[str, Decimal] = defaultdict(Decimal)
        opening: dict[str, Decimal] = defaultdict(Decimal)
        stressed: dict[str, Decimal] = defaultdict(Decimal)
        receipts: dict[str, Decimal] = defaultdict(Decimal)
        sources: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        largest: dict[str, Decimal] = defaultdict(Decimal)
        ordered = sorted(payments, key=lambda p: (p.deadline, p.key))
        for _, batch in groupby(ordered, key=lambda p: p.deadline):
            rows = list(batch)
            for p in rows:
                m = p.payer
                due[m] += p.amount
                if p.delayed:
                    late[m] += p.amount
                deficit = due[m] - receipts[m]
                opening[m] = max(opening[m], deficit)
                stressed[m] = max(stressed[m], deficit + largest[m])
            for p in rows:
                if not p.delayed:
                    receipts[p.recipient] += p.amount
                    sources[p.recipient, p.payer] += p.amount
                    largest[p.recipient] = max(largest[p.recipient], sources[p.recipient, p.payer])

        lines = []
        for m, used in sorted(gross.items()):
            if not ZERO <= opening[m] <= stressed[m] <= due[m] <= used:
                raise risk_error("LIQUIDITY_INCONSISTENT", 409)
            shock = trace_payments(reference, buffer=ZERO, stop_member=m) if due[m] else None
            # A single large deal must not evade the impact test. Simulated new
            # receipts can never fund a purchase or loosen the existing ceiling.
            if m in new_payers:
                after = trace_payments(projected, buffer=ZERO, stop_member=m)
                if shock is None or after.secondary > shock.secondary:
                    shock = after
            impact = shock.secondary if shock else ZERO
            penalty = (min(impact, debt_limit) * weight_bps / 10000).quantize(
                step, rounding=ROUND_CEILING
            )
            # Held, unaccepted, future and pending purchases consume their full amount.
            required = used - due[m] + stressed[m]
            budget = budgets.get(m)
            ceiling = ZERO
            overdue = bool(late[m] or m in exceptions)
            fraction = exceptions.get(m, 0)
            if expired:
                reason = "EXPIRED"
            elif budget is None:
                reason = "UNASSIGNED"
            elif not budget:
                reason = "ZERO_BUDGET"
            elif overdue and not fraction:
                reason = "OVERDUE"
            else:
                before = min(debt_limit, budget + due[m] - stressed[m])
                ceiling = max(ZERO, before - penalty).quantize(step, rounding=ROUND_FLOOR)
                if fraction:
                    ceiling = (ceiling * fraction / 10000).quantize(step, rounding=ROUND_FLOOR)
                reason = "WORKOUT" if fraction else "OPEN"
                if used >= ceiling:
                    reason = "OVER_LIMIT" if used > ceiling else "AT_LIMIT"
            lines.append(
                LiquidityLine(
                    m,
                    used,
                    due[m],
                    late[m],
                    opening[m],
                    stressed[m],
                    required,
                    impact,
                    shock.affected if shock else 0,
                    penalty,
                    budget,
                    ceiling,
                    max(ZERO, ceiling - used),
                    max(ZERO, used - ceiling),
                    reason,
                )
            )
        return sorted(lines, key=lambda row: (-row.impact, -row.excess, row.member_id))
