"""Individual fee invoices, reusable change and release of unused rush advances."""

from dataclasses import dataclass, fields, replace
from decimal import Decimal
from typing import Annotated

from pydantic import Field

from cooperative_clearing.modules.risk.domain.backup_economics import ZERO, BackupDecision
from cooperative_clearing.modules.risk.domain.booking_funding import FundingAudit, FundingMonth
from cooperative_clearing.modules.risk.domain.booking_funding import summarize as funded_summary


@dataclass(frozen=True)
class Account:
    fee: Decimal = ZERO
    paid: Decimal = ZERO
    due: Decimal = ZERO
    draw: int = 0
    change: Decimal = ZERO


@dataclass(frozen=True)
class Allocation:
    buyer: Account = Account()
    maker: Account = Account()
    rush_change: Decimal = ZERO
    refunded: Decimal = ZERO
    cash_back: int = 0


@dataclass(frozen=True)
class EconomicMonth:
    warnings: list[int]
    incidents: list[int]
    decision: BackupDecision
    lines: list[Allocation]
    totals: Allocation
    funding: Annotated[FundingMonth | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class EconomicAudit:
    candidates: int
    shared: int
    rejected: int
    selected_shared: int
    expected_net: Decimal
    totals: Allocation
    funding: Annotated[FundingAudit | None, Field(exclude_if=lambda v: v is None)] = None


def collect(old: Account, fee: Decimal, available: int) -> Account:
    """Spend personal change first, leaving any unpaid invoice with its original owner."""
    owed = old.due + fee
    paid = min(owed, old.change + max(0, available))
    draw = max(0, int((paid - old.change).to_integral_value(rounding="ROUND_CEILING")))
    change = old.change + draw - paid
    if not 0 <= change < 1 or draw > max(0, available):
        raise AssertionError("invalid booking payment")
    return Account(fee, paid, owed - paid, draw, change)


def release(current: Allocation, rush_change: Decimal, refund: Decimal) -> Allocation:
    """Only whole units can rejoin the production ledger. Fractions stay liquid."""
    liquid = current.maker.change - rush_change + refund
    if not 0 <= rush_change <= current.maker.change or refund < 0:
        raise AssertionError("invalid release of advances")
    units = int(liquid)
    return Allocation(
        current.buyer, replace(current.maker, change=liquid - units), rush_change, refund, units
    )


def combine(rows: list[Allocation], *, successive: bool = False) -> Allocation:
    def total(accounts: list[Account]) -> Account:
        result = Account(
            **{f.name: sum(getattr(a, f.name) for a in accounts) for f in fields(Account)}
        )
        if successive:
            result = replace(result, due=accounts[-1].due, change=accounts[-1].change)
        return result

    return Allocation(
        total([row.buyer for row in rows]), total([row.maker for row in rows]),
        sum((row.rush_change for row in rows), ZERO),
        sum((row.refunded for row in rows), ZERO),
        sum(row.cash_back for row in rows),
    )


def summarize(months: list[EconomicMonth]) -> EconomicAudit:
    plans = [m.decision for m in months]
    funded = [m.funding for m in months if m.funding]
    return EconomicAudit(
        sum(p.candidates for p in plans),
        sum(p.shared for p in plans),
        sum(p.rejected for p in plans),
        sum(bool(q.groups) for p in plans for q in p.selected),
        sum((q.net for p in plans for q in p.selected), ZERO),
        combine([m.totals for m in months], successive=True),
        funded_summary(funded, plans) if funded else None,
    )
