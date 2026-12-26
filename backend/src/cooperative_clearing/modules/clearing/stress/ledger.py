"""Synthetic settlement at one weekly cutoff. All amounts are integer SIM units."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from cooperative_clearing.modules.clearing.domain.engine import ClearingInput, ClearingResult
from cooperative_clearing.modules.clearing.stress.benchmark import entry
from cooperative_clearing.modules.clearing.stress.market import (
    OPENING_CASH,
    WEEKLY_INCOME,
    Offer,
)


@dataclass(slots=True)
class Claim:
    order: Offer
    balance: int
    paid: int = 0
    cleared: int = 0


@dataclass(frozen=True, slots=True)
class Settlement:
    arrears: Counter[str]
    claims: Counter[str]
    blocked: int
    paid: int

    @property
    def funding_gap(self) -> int:
        # A stopped payer cannot be helped by extra money during the stoppage.
        return self.arrears.total() - self.blocked


class Ledger:
    def __init__(self, members: list[str], income: int = WEEKLY_INCOME) -> None:
        self.keys: set[str] = set()
        self.income = income
        self.cash = dict.fromkeys(members, OPENING_CASH)
        self.open: dict[str, Claim] = {}
        self.issued = 0
        self.paid = 0
        self.cleared = 0
        self.closed_by_clearing = 0
        self.late_contracts = 0

    def admit(self, offers: list[Offer]) -> None:
        for o in offers:
            if (
                o.key in self.keys
                or o.amount <= 0
                or o.buyer == o.supplier
                or o.buyer not in self.cash
                or o.supplier not in self.cash
            ):
                raise ValueError("Invalid claim")
            self.keys.add(o.key)
            self.open[o.key] = Claim(o, o.amount)
            self.issued += o.amount

    def budget(self, squeezed: bool) -> dict[str, int]:
        for m in self.cash:
            self.cash[m] += self.income
        return {m: value // 4 if squeezed else value for m, value in self.cash.items()}

    def snapshot(self, week: int, frozen: set[str], cap: int | None) -> ClearingInput:
        return ClearingInput(
            f"week-{week:02}",
            tuple(
                entry(
                    key,
                    c.order.buyer,
                    c.order.supplier,
                    c.balance,
                    frozen=c.order.buyer in frozen,
                    cap=cap,
                    version=1 + week - c.order.week,
                )
                for key, c in self.open.items()
            ),
        )

    def settle(
        self,
        week: int,
        budget: dict[str, int],
        stopped: set[str],
        plan: ClearingResult | None = None,
    ) -> Settlement:
        if plan is not None:
            for row in plan.entries:
                claim = self.open[row.obligation_id]
                if claim.balance != row.amount_before or row.cleared_amount % Decimal(1):
                    raise ArithmeticError("Stale or fractional simulated allocation")
                claim.balance -= int(row.cleared_amount)
                claim.cleared += int(row.cleared_amount)
            self.cleared += int(plan.total_cleared)
        debt: Counter[str] = Counter()
        claims: Counter[str] = Counter()
        incoming: Counter[str] = Counter()
        outgoing: Counter[str] = Counter()
        # Oldest due first, then order identifier. Receipts release at the NEXT cutoff.
        for key in sorted(self.open, key=lambda k: (self.open[k].order.week, k)):
            c = self.open[key]
            o = c.order
            free = 0 if o.buyer in stopped else budget[o.buyer] - outgoing[o.buyer]
            amount = min(c.balance, free)
            outgoing[o.buyer] += amount
            incoming[o.supplier] += amount
            c.paid += amount
            c.balance -= amount
            if c.balance < 0 or amount < 0 or c.balance + c.paid + c.cleared != o.amount:
                raise ArithmeticError("Claim conservation failed")
            if c.balance:
                debt[o.buyer] += c.balance
                claims[o.supplier] += c.balance
                if o.week == week:
                    self.late_contracts += 1
            else:
                if c.cleared == o.amount:
                    self.closed_by_clearing += 1
                del self.open[key]

        for m in self.cash:
            if not 0 <= outgoing[m] <= budget[m] <= self.cash[m]:
                raise ArithmeticError("Simulated cash limit exceeded")
            self.cash[m] += incoming[m] - outgoing[m]
        self.paid += outgoing.total()
        if (
            outgoing.total() != incoming.total()
            or self.issued != self.cleared + self.paid + debt.total()
            or sum(self.cash.values()) != len(self.cash) * (OPENING_CASH + week * self.income)
        ):
            raise ArithmeticError("Book conservation failed")
        return Settlement(debt, claims, sum(debt[m] for m in stopped), outgoing.total())
