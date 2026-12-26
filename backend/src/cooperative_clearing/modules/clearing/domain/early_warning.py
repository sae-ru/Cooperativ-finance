"""Payment dependencies at daily cutoffs, without an assumed future clearing cycle."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, localcontext

from cooperative_clearing.modules.clearing.domain.engine import (
    CALCULATION_PRECISION,
    ClearingInput,
    ClearingInputEntry,
    ClearingPolicyParameters,
    calculate_clearing,
    clearing_error,
)
from cooperative_clearing.modules.clearing.domain.invariants import verify_allocations

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class Payment:
    key: str
    payer: str
    recipient: str
    deadline: date
    amount: Decimal
    delayed: bool
    partial_allowed: bool = True


@dataclass(slots=True)
class Dependency:
    member_id: str
    due: Decimal = ZERO
    expected: Decimal = ZERO
    opening_required: Decimal = ZERO
    delayed: Decimal = ZERO
    direct: Decimal = ZERO
    missing_receipts: Decimal = ZERO
    secondary: Decimal = ZERO
    indivisible: Decimal = ZERO
    first_shortfall: date | None = None
    largest_missing_from: str | None = None
    largest_missing: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class WarningReport:
    stopped_member_id: str | None
    due: Decimal
    delayed: Decimal
    direct: Decimal
    secondary: Decimal
    indivisible: Decimal
    affected: int
    members: list[Dependency]


def trace_payments(
    payments: list[Payment],
    *,
    buffer: Decimal,
    stop_largest: bool = False,
    stop_member: str | None = None,
    opening: dict[str, Decimal] | None = None,
) -> WarningReport:
    """Stress a funded reference book. Receipts become spendable the following day."""
    with localcontext(prec=CALCULATION_PRECISION):
        if (
            not buffer.is_finite()
            or buffer < 0
            or (stop_largest and stop_member is not None)
            or len({p.key for p in payments}) != len(payments)
        ):
            raise clearing_error("PAYMENT_SCENARIO_INVALID")
        rows = sorted(payments, key=lambda p: (p.deadline, p.key))
        members: dict[str, Dependency] = {}
        daily: dict[date, list[Payment]] = defaultdict(list)
        for p in rows:
            if not p.amount.is_finite() or p.amount <= 0 or p.payer == p.recipient:
                raise clearing_error("PAYMENT_SCENARIO_INVALID")
            daily[p.deadline].append(p)
            members.setdefault(p.payer, Dependency(p.payer))
            members.setdefault(p.recipient, Dependency(p.recipient))

        # Minimum opening cash for each account if ALL promised payments arrive.
        for batch in daily.values():
            for p in batch:
                row = members[p.payer]
                row.due += p.amount
                row.opening_required = max(row.opening_required, row.due - row.expected)
                if p.delayed:
                    row.delayed += p.amount
            for p in batch:
                members[p.recipient].expected += p.amount

        if stop_largest:
            stop_member = min(
                (m for m in members if members[m].due > members[m].delayed),
                key=lambda m: (members[m].delayed - members[m].due, m),
                default=None,
            )
        elif stop_member is not None and (
            stop_member not in members or not members[stop_member].due
        ):
            raise clearing_error("PAYMENT_SCENARIO_INVALID")

        if opening is None:
            opening = {m: r.opening_required for m, r in members.items()}
        if opening.keys() != members.keys() or any(
            not value.is_finite() or value < members[m].opening_required
            for m, value in opening.items()
        ):
            raise clearing_error("PAYMENT_SCENARIO_INVALID")
        cash = {m: value + buffer for m, value in opening.items()}
        initial = sum(cash.values(), ZERO)
        unpaid: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for day, batch in daily.items():
            receipts: dict[str, Decimal] = defaultdict(Decimal)
            for p in batch:
                row = members[p.payer]
                if p.delayed or p.payer == stop_member:
                    paid = ZERO
                    row.direct += p.amount
                else:
                    paid = min(cash[p.payer], p.amount)
                    if not p.partial_allowed and ZERO < paid < p.amount:
                        # The contract rejects a partial payment. Keep the available
                        # funds for later deadlines instead of crediting the recipient.
                        row.indivisible += p.amount
                        paid = ZERO
                    if paid < p.amount:
                        row.secondary += p.amount - paid
                        row.first_shortfall = row.first_shortfall or day
                cash[p.payer] -= paid
                receipts[p.recipient] += paid
                if paid < p.amount:
                    unpaid[p.recipient, p.payer] += p.amount - paid
                    members[p.recipient].missing_receipts += p.amount - paid
            for m, amount in receipts.items():
                cash[m] += amount

        for (recipient, payer), amount in sorted(unpaid.items()):
            row = members[recipient]
            if amount > row.largest_missing:
                row.largest_missing = amount
                row.largest_missing_from = payer
        ordered = sorted(
            members.values(),
            key=lambda r: (
                r.first_shortfall or date.max,
                -r.secondary,
                -r.direct,
                -r.missing_receipts,
                r.member_id,
            ),
        )
        direct = sum((r.direct for r in ordered), ZERO)
        secondary = sum((r.secondary for r in ordered), ZERO)
        if (
            sum(cash.values(), ZERO) != initial
            or sum((r.missing_receipts for r in ordered), ZERO) != direct + secondary
            or any(
                not ZERO <= r.secondary - r.indivisible <= r.missing_receipts
                or r.direct + r.secondary > r.due
                for r in ordered
            )
        ):
            raise clearing_error("PAYMENT_BALANCE_MISMATCH", 409)
        return WarningReport(
            stop_member,
            sum((r.due for r in ordered), ZERO),
            sum((r.delayed for r in ordered), ZERO),
            direct,
            secondary,
            sum((r.indivisible for r in ordered), ZERO),
            sum(r.secondary > 0 for r in ordered),
            ordered,
        )


def marginal_bilateral(
    existing: tuple[ClearingInputEntry, ...],
    purchase: ClearingInputEntry,
    policy: ClearingPolicyParameters,
) -> Decimal:
    """Extra reduction of old seller debt after adding ONE accepted purchase in isolation."""
    if not existing:
        return ZERO
    pair = {purchase.debtor_member_id, purchase.creditor_member_id}
    if len(pair) != 2 or any(
        e.unit_id != purchase.unit_id or {e.debtor_member_id, e.creditor_member_id} != pair
        for e in existing
    ):
        raise clearing_error("PAYMENT_SCENARIO_INVALID")

    def reduction(source: ClearingInput) -> tuple[Decimal, Decimal] | None:
        plan = calculate_clearing(source, policy)
        verify_allocations(source, policy, plan)
        if "ITERATION_LIMIT_REACHED" in plan.warnings:
            return None
        seller = sum(
            (
                e.cleared_amount
                for e in plan.entries
                if e.debtor_member_id == purchase.creditor_member_id
            ),
            ZERO,
        )
        new = sum(
            (e.cleared_amount for e in plan.entries if e.obligation_id == purchase.obligation_id),
            ZERO,
        )
        return seller, new

    with localcontext(prec=CALCULATION_PRECISION):
        source = ClearingInput("pair-review", existing)
        before = reduction(source)
        after = reduction(replace(source, entries=(*existing, purchase)))
        if before is None or after is None:
            return ZERO
        return max(ZERO, min(after[1], after[0] - before[0]))
