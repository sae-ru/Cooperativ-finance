"""Age open principal and simulate settlements with no replenishment of personal cash."""

from collections import defaultdict, deque
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

from cooperative_clearing.modules.clearing.domain.early_warning import ZERO, Payment
from cooperative_clearing.modules.clearing.domain.engine import (
    CALCULATION_PRECISION,
    clearing_error,
)


@dataclass(frozen=True, slots=True)
class Debtor:
    member_id: str
    amount: Decimal
    count: int
    oldest_days: int
    over_horizon: Decimal


@dataclass(frozen=True, slots=True)
class Arrears:
    total: Decimal
    count: int
    over_horizon: Decimal
    members: list[Debtor]


def aging(payments: list[Payment], as_of: date, horizon_days: int) -> Arrears:
    """Only recognized delayed principal. Age is measured in UTC calendar days."""
    with localcontext(prec=CALCULATION_PRECISION):
        rows: dict[str, list[Payment]] = defaultdict(list)
        for p in payments:
            if p.delayed:
                rows[p.payer].append(p)
        members = []
        for member, items in rows.items():
            days = [max(0, (as_of - p.deadline).days) for p in items]
            members.append(
                Debtor(
                    member,
                    sum((p.amount for p in items), ZERO),
                    len(items),
                    max(days),
                    sum(
                        (p.amount for p, d in zip(items, days, strict=True) if d >= horizon_days),
                        ZERO,
                    ),
                )
            )
        return Arrears(
            sum((m.amount for m in members), ZERO),
            sum(m.count for m in members),
            sum((m.over_horizon for m in members), ZERO),
            sorted(members, key=lambda m: (-m.oldest_days, -m.amount, m.member_id)),
        )


@dataclass(frozen=True, slots=True)
class Settlement:
    cash: dict[str, Decimal]
    unpaid: list[Payment]
    paid: Decimal


def settle_period(
    payments: list[Payment],
    opening: dict[str, Decimal],
    start: date,
    end: date,
    stopped: set[str],
    *,
    unavailable: frozenset[str] = frozenset(),
    installments: dict[str, Decimal] | None = None,
    payments_by_day: dict[str, list[tuple[date, Decimal]]] | None = None,
) -> Settlement:
    """Retry oldest first. Only a new deadline or a receipt can unlock payment."""
    with localcontext(prec=CALCULATION_PRECISION):
        if (
            start > end
            or len({p.key for p in payments}) != len(payments)
            or any(not x.is_finite() or x < 0 for x in opening.values())
            or any(
                p.payer == p.recipient
                or p.payer not in opening
                or p.recipient not in opening
                or not p.amount.is_finite()
                or p.amount <= 0
                or p.deadline > end
                for p in payments
            )
        ):
            raise clearing_error("PAYMENT_SCENARIO_INVALID")
        caps = installments or {}
        if not caps.keys() <= {p.key for p in payments if p.delayed and p.partial_allowed}:
            raise clearing_error("PAYMENT_SCENARIO_INVALID")
        parked: dict[str, Payment] = {}
        cash = opening.copy()
        queues: dict[str, deque[Payment]] = defaultdict(deque)
        due: dict[date, set[str]] = defaultdict(set)
        for p in sorted(payments, key=lambda r: (r.deadline, r.key)):
            if p.key in caps:
                cap = caps[p.key]
                if not cap.is_finite() or not ZERO <= cap <= p.amount:
                    raise clearing_error("PAYMENT_SCENARIO_INVALID")
                if cap < p.amount:
                    parked[p.key] = replace(p, amount=p.amount - cap)
                    if not cap:
                        continue
                    p = replace(p, amount=cap)
            queues[p.payer].append(p)
            due[max(start, p.deadline)].add(p.payer)
        paid = ZERO
        day = start
        while day <= end:
            receipts: dict[str, Decimal] = defaultdict(Decimal)
            for m in sorted(due.get(day, set()) - stopped):
                queue = queues[m]
                while cash[m] and queue and queue[0].deadline <= day:
                    p = queue[0]
                    if p.key in unavailable or (not p.partial_allowed and cash[m] < p.amount):
                        break
                    amount = min(cash[m], p.amount)
                    cash[m] -= amount
                    receipts[p.recipient] += amount
                    paid += amount
                    if payments_by_day is not None:
                        payments_by_day.setdefault(p.key, []).append((day, amount))
                    queue.popleft()
                    if amount < p.amount:
                        queue.appendleft(replace(p, amount=p.amount - amount))
            if day == end:
                # Surplus left after every mandatory payment can retire the oldest
                # deferred balance. End-of-day receipts are still unavailable.
                for key, p in list(parked.items()):
                    if p.payer in stopped or queues[p.payer] or key in unavailable:
                        continue
                    early = min(cash[p.payer], p.amount)
                    if early:
                        cash[p.payer] -= early
                        receipts[p.recipient] += early
                        paid += early
                        if payments_by_day is not None:
                            payments_by_day.setdefault(p.key, []).append((day, early))
                        if early == p.amount:
                            del parked[key]
                        else:
                            parked[key] = replace(p, amount=p.amount - early)
            day += timedelta(days=1)
            for m, amount in receipts.items():
                cash[m] += amount
                if queues.get(m):
                    due[day].add(m)
        for queue in queues.values():
            for p in queue:
                amount = p.amount + (parked[p.key].amount if p.key in parked else ZERO)
                parked[p.key] = replace(p, delayed=True, amount=amount)
        unpaid = sorted(
            parked.values(),
            key=lambda r: (r.deadline, r.key),
        )
        if sum(opening.values(), ZERO) != sum(cash.values(), ZERO) or paid + sum(
            (p.amount for p in unpaid), ZERO
        ) != sum((p.amount for p in payments), ZERO):
            raise clearing_error("PAYMENT_BALANCE_MISMATCH", 409)
        return Settlement(cash, unpaid, paid)
