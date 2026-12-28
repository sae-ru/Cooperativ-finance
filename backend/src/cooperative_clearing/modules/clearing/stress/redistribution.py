"""Matched residual-order policies and a separate, after-the-fact individual audit."""

from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from cooperative_clearing.modules.clearing.stress.insurance import LINES
from cooperative_clearing.modules.risk.domain.adaptive_sharing import BenefitDecision, Conditions
from cooperative_clearing.modules.risk.domain.coordination import Sale
from cooperative_clearing.modules.risk.domain.deferred_demand import DemandBook
from cooperative_clearing.modules.risk.domain.gain_sharing import (
    Distribution,
    Participant,
    SharingRules,
    SharingTotals,
    distribute,
)
from cooperative_clearing.modules.risk.domain.redistribution import (
    Job,
    Link,
    Position,
    RoutingPriority,
    Terms,
    optimize,
)


class RoutingControls(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    sharing: SharingRules | None = Field(None, exclude_if=lambda v: v is None)
    initial: int = Field(1, strict=True, ge=0, le=3)
    neighbors: int = Field(3, strict=True, ge=0, le=LINES - 1)
    transfer_price: int = Field(2, strict=True, ge=0, le=1_000_000)
    storage_cost: int = Field(1, strict=True, ge=0, le=1_000_000)
    freight: int = Field(1, strict=True, ge=0, le=1_000_000)
    loss_limit: int = Field(0, strict=True, ge=0, le=1_000_000)
    transfer: bool = Field(True, strict=True)
    substitute: bool = Field(True, strict=True)


@dataclass(frozen=True)
class RoutingMonth:
    transferred: int
    replaced: int
    spot: int
    storage: int
    paid: int
    debt: int
    freight: int
    loss: int
    optimal: bool
    sharing: Annotated[SharingTotals[int] | None, Field(exclude_if=lambda v: v is None)] = None
    dynamic: Annotated[BenefitDecision[int] | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class MemberBenefits:
    contribution: int
    compensation: int
    dividend: int
    worst_wallet_gap: int
    first_wallet_gap: int | None
    insurance: Annotated[int | None, Field(exclude_if=lambda v: v is None)] = None
    buyer_support: Annotated[int | None, Field(exclude_if=lambda v: v is None)] = None
    maker_support: Annotated[int | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class AdaptiveBenefits:
    peak_target: int
    minimum_rate_bps: int
    maximum_rate_bps: int
    postponed: int
    insurance: int
    buyer_support: int
    maker_support: int


@dataclass(frozen=True)
class BenefitAudit:
    margin: int
    contributed: int
    paid: int
    dividends: int
    balance: int
    unpaid_months: int
    worst_wallet_gap: int
    wallet_months: int
    adaptive: Annotated[AdaptiveBenefits | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class MemberAudit:
    role: str
    number: int
    direct_loss: int
    worst_drop: int
    first_breach: int | None
    end_change: int
    sharing: Annotated[MemberBenefits | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class RoutingAudit:
    transferred: int
    replaced: int
    storage: int
    freight: int
    unfinished: int
    worst_loss: int
    worst_drop: int
    breaches: int
    members: list[MemberAudit]
    sharing: Annotated[BenefitAudit | None, Field(exclude_if=lambda v: v is None)] = None


class RoutingState:
    def __init__(
        self, rules: RoutingControls, terms: Terms, mode: str, local: "RoutingState | None" = None
    ) -> None:
        self.recovery = mode.startswith(("RECOVERY", "GUARDED"))
        self.prioritize = mode.startswith(("PRIORITY", "GUARDED"))
        self.local = (
            local
            if mode.startswith(("SHARED", "BALANCED", "RECOVERY", "PRIORITY", "GUARDED"))
            else None
        )
        self.postponed = 0
        self.target = 0
        self.dynamic = mode.startswith(("BALANCED", "RECOVERY", "PRIORITY", "GUARDED"))
        self.deliveries: list[int] = []
        self.wallets: list[list[int]] = []
        self.primary: list[list[int]] = []
        self.openings: list[tuple[list[int], list[int]]] = []
        self.payments: list[Distribution] = []
        self.balance = self.cursor = self.margin = 0
        if not self.dynamic and rules.sharing and rules.sharing.adaptive:
            rules = rules.model_copy(
                update={"sharing": rules.sharing.model_copy(update={"adaptive": None})}
            )
        self.rules = rules
        self.terms = terms
        self.enforce = mode.startswith(
            ("SAFE", "SHARED", "BALANCED", "RECOVERY", "PRIORITY", "GUARDED")
        )
        self.links = (
            []
            if mode.startswith("LOCAL")
            else [
                Link(str((i + d) % LINES), str(i), rules.transfer, rules.substitute)
                for i in range(LINES)
                for d in range(1, rules.neighbors + 1)
            ]
        )
        self.debt = [0] * LINES
        self.loss = [0] * LINES
        self.first_loss: list[int | None] = [None] * LINES
        self.goods = [0] * LINES
        self.history: list[RoutingMonth] = []
        self.positions: list[list[int]] = []
        self.paid = 0

    def budget(self, i: int, funds: int) -> int:
        rules = self.rules.sharing
        if self.local is None or rules is None:
            return funds
        m = len(self.history)
        return rules.purchase_budget(
            funds, self.terms.price, self.local.wallets[m][i], self.local.primary[m][i]
        )

    def pay_previous(self, cash: list[int], due: list[int]) -> None:
        self.paid = 0
        for i in range(LINES):
            paid = min(self.debt[i], max(0, cash[i] - due[i]))
            self.debt[i] -= paid
            cash[i] -= paid
            self.paid += paid

    def settle(
        self,
        *,
        sales: list[Sale],
        room: list[int],
        stock: int,
        available: list[int],
        next_income: int,
        owned: list[int],
        cash: list[int],
        wallets: list[int],
        late: list[int],
        capacity: int,
        arrivals: list[int],
        future: list[int],
        supply_floor: int,
        buffers: list[int],
        premium: list[int],
        premium_room: int,
        cap_bps: int,
        fund_gap: int,
        book: DemandBook | None = None,
        installed: list[int] | None = None,
    ) -> tuple[RoutingMonth, int, int]:
        """The primary round has closed. Never spend incoming ring payments or new wages."""
        t = self.terms
        people = {}
        orders = []
        unguarded: dict[str, Position] = {}
        month_index = len(self.history)
        rules = self.rules.sharing
        floors = [0] * LINES
        urgent: dict[str, int] = {}
        entry: dict[str, int] = {}
        reserved: dict[str, int] = {}
        wallets_held: dict[str, int] = {}
        needed = 0
        policy = book.policy.priority if book and self.prioritize else None
        if self.local and rules:
            # Same date and premium regime only, never a future observation.
            floors = [rules.floor(t.price, w) for w in self.local.wallets[month_index]]
        for i, s in enumerate(sales):
            key = str(i)
            buyer = f"b{i}"
            slots = (installed[i] if installed is not None else capacity) - s.sold
            people[key] = Position(
                room[i],
                owned[i],
                available[i],
                slots,
                max(0, self.rules.loss_limit - self.loss[i]),
                line_capacity=slots,
            )
            held = owned[i] - available[i]
            protected = max(floors[i], held * t.price - next_income)
            if policy:
                rush, first, quota = policy.tiers(i, month_index + 1, arrivals[i])
                urgent[key] = max(0, rush - s.sold)
                entry[key] = max(0, first - s.sold)
                reserved[key] = max(0, quota - s.sold)
                _, _, upcoming = policy.tiers(i, month_index + 2, future[i])
                # Do not pledge next month's expected earnings. Credit any
                # wallet protection that is already in force once.
                wallets_held[buyer] = max(0, upcoming * t.price - protected)
                needed += upcoming
            spendable = wallets[i] - sales[i - 1].sold * t.wage
            people[buyer] = Position(max(0, spendable - protected))
            if self.dynamic:
                unguarded[buyer] = Position(
                    max(0, spendable - max(0, held * t.price - next_income))
                )
            missing = max(0, arrivals[i] - installed[i]) if installed is not None else 0
            orders.append(Job(key, buyer, s.finance_gap + s.material_gap + missing))
            self.goods[i] += s.sold
        # At most three slots per production line. Only spare lines can
        # deliver beyond a buyer's regular quota, at the full price.
        overflow: dict[str, int] = {}
        reorders: dict[str, int] = {}
        tiers = (
            RoutingPriority(urgent, entry, reserved, wallets_held, max(0, needed - supply_floor))
            if policy
            else None
        )
        if self.recovery and book:
            for i in range(LINES):
                if not sales[i].buy_gap:
                    eligible, repeat = book.supplemental(i)
                    if eligible:
                        overflow[str(i)] = eligible
                    if repeat:
                        reorders[str(i)] = repeat
        # Extra rounds can match many small residual orders at once.
        # Keep the previous bound for the established policies.
        search = 16384 if self.recovery else 1024
        result = optimize(
            t,
            people,
            orders,
            stock,
            self.links,
            enforce=self.enforce,
            search=search,
            additional=overflow,
            reorders=reorders,
            priority=tiers,
        )
        extra_delayed = 0
        if self.dynamic and any(people[k] != p for k, p in unguarded.items()):
            # A dry run isolates the effect of the wallet floor. Never post these moves.
            free_plan = optimize(
                t,
                people | unguarded,
                orders,
                stock,
                self.links,
                search=search,
                additional=overflow,
                reorders=reorders,
                priority=tiers,
            )
            extra_delayed = max(0, free_plan.filled - result.filled)
        filled = [0] * LINES
        for move in result.moves:
            dest = int(move.producer)
            maker = dest if move.kind == "TRANSFER" else int(move.source)
            filled[dest] += move.lots
            self.goods[dest] += move.lots
            wallets[(maker + 1) % LINES] += t.wage * move.lots
        self.deliveries = [s.sold + filled[i] for i, s in enumerate(sales)]
        if sum(self.deliveries) > capacity * LINES:
            raise AssertionError("line capacity exceeded")
        earnings = []
        for i in range(LINES):
            ch = result.changes[str(i)]
            earnings.append(ch.delta - (owned[i] - ch.owned) * t.storage)
            cash[i] += ch.received - ch.spent - ch.paid
            wallets[i] -= result.changes[f"b{i}"].spent
            self.loss[i] += ch.loss
            if self.loss[i] > self.rules.loss_limit and self.first_loss[i] is None:
                self.first_loss[i] = len(self.history) + 1
            self.debt[i] += ch.unpaid
            owned[i] = ch.owned
            self.paid += ch.paid
            if self.enforce and self.loss[i] > self.rules.loss_limit:
                raise AssertionError("cumulative personal loss exceeded")
        values = [cash[i] + t.raw * owned[i] - late[i] - self.debt[i] for i in range(LINES)] + [
            wallets[i] + t.price * self.goods[i] for i in range(LINES)
        ]
        self.margin += max(0, sum(earnings))
        settlement = None
        dynamic = None
        if self.local and rules:
            reference = self.local.positions[month_index]
            participants = {}
            finance_gap = 0
            for i in range(LINES):
                liquid = 0 if late[i] or self.debt[i] else max(0, cash[i] - buffers[i])
                refused = max(0, sales[i].finance_gap - max(0, filled[i] - sales[i].material_gap))
                finance_gap += refused
                cost = t.wage + (0 if owned[i] else t.raw)
                # Retain the pre-ring budget for the personal premium cap.
                # Current incoming ring payments cannot raise this limit.
                base = max(0, room[i] + premium[i] + earnings[i] - result.changes[str(i)].paid)
                participants[str(i)] = Participant(
                    earnings[i],
                    values[i] - reference[i],
                    liquid,
                    maker_need=max(0, cost - liquid) if refused else 0,
                    premium_base=base,
                    premium=premium[i],
                )
                b = LINES + i
                participants[str(b)] = Participant(
                    0,
                    values[b] - reference[b],
                    0,
                    wallets[i],
                    floors[i],
                    buyer_need=max(0, t.price - wallets[i])
                    if sales[i].sold + filled[i] < arrivals[i]
                    else 0,
                )
            payment = distribute(
                rules,
                t.price,
                participants,
                opening=self.balance,
                cursor=self.cursor,
                conditions=Conditions(
                    max(1, sum(arrivals)),
                    max(0, sum(s.buy_gap for s in sales) - self.postponed),
                    finance_gap,
                    self.postponed + extra_delayed,
                    fund_gap,
                    premium_room,
                    cap_bps,
                ),
                recent_paid=[r.totals.paid for r in self.payments[-12:]],
                previous_target=self.target,
            )
            self.payments.append(payment)
            dynamic = payment.dynamic
            if dynamic:
                self.target = dynamic.target
            self.cursor = payment.cursor
            settlement = payment.totals
            self.balance = settlement.balance
            for i in range(LINES):
                cash[i] += payment.lines[str(i)].net
                wallets[i] += payment.lines[str(i + LINES)].net
            for k in range(2 * LINES):
                values[k] += payment.lines[str(k)].net
        if book and book.policy.priority and book.policy.priority.forecast and not self.links:
            # The forecast overlay only uses the funded base plan for this date.
            free = [
                0 if late[i] or self.debt[i] else max(0, room[i] - owned[i] * t.storage)
                for i in range(LINES)
            ]
            self.openings.append(([s.sold for s in sales], free))
        self.wallets.append(wallets.copy())
        self.primary.append([s.revenue for s in sales])
        self.positions.append(values)
        month = RoutingMonth(
            result.filled - result.replaced,
            result.replaced,
            result.spot,
            result.storage,
            self.paid,
            sum(self.debt),
            result.freight,
            sum(ch.loss for ch in result.changes.values()),
            result.optimal,
            settlement,
            dynamic,
        )
        self.history.append(month)
        # Among affordable unfilled orders, exhaust material refusals first.
        material = sum(min(s.material_gap, filled[i]) for i, s in enumerate(sales))
        if installed is None:
            extra = sum(max(0, n - arrivals[i]) for i, n in enumerate(self.deliveries))
            return month, material, result.filled - material - extra
        finance = sum(
            min(s.finance_gap, max(0, filled[i] - s.material_gap)) for i, s in enumerate(sales)
        )
        return month, material, finance

    def audit(self, baseline: "RoutingState") -> RoutingAudit:
        members = []
        wallet_months: set[int] = set()
        worst_wallet_gap = 0
        rules = self.rules.sharing
        for k in range(2 * LINES):
            changes = [p[k] - b[k] for p, b in zip(self.positions, baseline.positions, strict=True)]
            direct = self.loss[k] if k < LINES else 0
            first = next((m for m, v in enumerate(changes, 1) if v < -self.rules.loss_limit), None)
            if k < LINES and (crossing := self.first_loss[k]) is not None:
                first = min(first, crossing) if first else crossing
            share = None
            if rules:
                gaps = (
                    [
                        max(0, rules.floor(self.terms.price, b[k - LINES]) - w[k - LINES])
                        for w, b in zip(self.wallets, baseline.wallets, strict=True)
                    ]
                    if k >= LINES
                    else [0]
                )
                dates = [i for i, gap in enumerate(gaps, 1) if gap]
                wallet_months.update(dates)
                worst_wallet_gap = max(worst_wallet_gap, max(gaps))
                if dates:
                    first = min(first, dates[0]) if first else dates[0]
                lines = [d.lines[str(k)] for d in self.payments]
                share = MemberBenefits(
                    sum(r.contribution for r in lines),
                    sum(r.compensation for r in lines),
                    sum(r.dividend for r in lines),
                    max(gaps),
                    dates[0] if dates else None,
                    sum(r.insurance or 0 for r in lines) if self.dynamic else None,
                    sum(r.buyer_support or 0 for r in lines) if self.dynamic else None,
                    sum(r.maker_support or 0 for r in lines) if self.dynamic else None,
                )
            members.append(
                MemberAudit(
                    "MAKER" if k < LINES else "BUYER",
                    1 + k % LINES,
                    direct,
                    max(0, -min(changes)),
                    first,
                    changes[-1],
                    share,
                )
            )
        summary = None
        if rules:
            totals = [d.totals for d in self.payments]
            adaptive = None
            choices = [d.dynamic for d in self.payments if d.dynamic]
            if choices:
                adaptive = AdaptiveBenefits(
                    max(d.target for d in choices),
                    min(d.rate_bps for d in choices),
                    max(d.rate_bps for d in choices),
                    sum(d.postponed for d in choices),
                    sum(d.insurance for d in choices),
                    sum(d.buyer_support for d in choices),
                    sum(d.maker_support for d in choices),
                )
            summary = BenefitAudit(
                self.margin,
                sum(r.contributed for r in totals),
                sum(r.paid for r in totals),
                sum(r.dividends for r in totals),
                self.balance,
                sum(r.unpaid > 0 for r in totals),
                worst_wallet_gap,
                len(wallet_months),
                adaptive,
            )
        return RoutingAudit(
            sum(m.transferred for m in self.history),
            sum(m.replaced for m in self.history),
            sum(m.storage for m in self.history),
            sum(m.freight for m in self.history),
            sum(not m.optimal for m in self.history),
            max(self.loss),
            max(m.worst_drop for m in members),
            sum(
                m.first_breach is not None or m.direct_loss > self.rules.loss_limit for m in members
            ),
            members,
            summary,
        )
