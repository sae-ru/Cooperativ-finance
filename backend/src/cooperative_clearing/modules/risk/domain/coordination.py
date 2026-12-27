"""One product, indivisible lots and a shared spot market. All decisions use funded cash."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from cooperative_clearing.modules.risk.domain.cash_forecast import reserve_units
from cooperative_clearing.modules.risk.domain.insurance import units
from cooperative_clearing.modules.risk.domain.premiums import FundingPlan, capped_split
from cooperative_clearing.modules.risk.domain.reserve import _split
from cooperative_clearing.modules.risk.domain.types import risk_error


@dataclass(frozen=True)
class Offer:
    lots: int
    wallet: int
    cash: int
    owned: int


@dataclass(frozen=True)
class Sale:
    sold: int
    used: int
    revenue: int
    discount: int
    cost: int
    buy_gap: int
    finance_gap: int
    material_gap: int


def _divide(amounts: list[int], limit: int, start: int) -> list[int]:
    """Rotate ties between months without changing ownership of stock."""
    keys = [f"{(i - start) % len(amounts):04}" for i in range(len(amounts))]
    split = _split(dict(zip(keys, amounts, strict=True)), limit)
    return [split[k] for k in keys]


@dataclass(frozen=True)
class Market:
    price: int
    raw: int
    wage: int
    discount_bps: int

    def __post_init__(self) -> None:
        if self.raw <= 0 or self.wage <= 0 or self.price < self.raw + self.wage:
            raise risk_error("LIQUIDITY_INVALID")

    @property
    def minimum(self) -> int:
        return max(self.price - self.price * self.discount_bps // 10000, self.raw + self.wage)

    def affordable(self, o: Offer) -> int:
        regular, remainder = divmod(o.wallet, self.price)
        return min(o.lots, regular + remainder // self.minimum)

    def ready(self, o: Offer) -> int:
        return min(
            self.affordable(o),
            o.cash // self.wage,
            (o.cash + o.owned * self.raw) // (self.raw + self.wage),
        )

    def sell(
        self,
        orders: list[Offer],
        stock: int,
        start: int = 0,
        *,
        hold: int | None = None,
        priority: list[tuple[int, int, int]] | None = None,
    ) -> list[Sale]:
        """Use paid inputs only to relieve a binding cash or material constraint."""
        ready = [self.ready(o) for o in orders]
        cost = self.raw + self.wage
        # Minimum draw necessary to finance the desired batches.
        used = [
            max(0, (n * cost - o.cash + self.raw - 1) // self.raw)
            for n, o in zip(ready, orders, strict=True)
        ]
        need = max(0, sum(ready) - stock - sum(used))
        if hold is not None:
            excess = sum(o.owned for o in orders) - hold
            need = max(need, excess - sum(used))
        extra = _divide(
            [min(o.owned, ready[i]) - used[i] for i, o in enumerate(orders)], need, start
        )
        used = [n + extra[i] for i, n in enumerate(used)]
        # Allocations of owned material already satisfy the same buyer's
        # first slots. Reserve only the uncovered part in each successive tier.
        if priority is not None:
            if len(priority) != len(orders):
                raise ValueError("priority count must match offers")
            protected = [0] * len(orders)
            for tier in (0, 1, 2):
                needs = [
                    max(0, min(n, priority[i][tier]) - used[i] - protected[i])
                    for i, n in enumerate(ready)
                ]
                if not any(needs):
                    continue
                awarded = _divide(needs, stock - sum(protected), start)
                protected = [v + awarded[i] for i, v in enumerate(protected)]
        else:
            protected = [0] * len(orders)
        # Outside protected tiers, full-price orders precede discounted lots.
        stock -= sum(protected)
        spot = [n - used[i] - protected[i] for i, n in enumerate(ready)]
        regular = _divide(
            [
                min(spot[i], max(0, o.wallet // self.price - used[i] - protected[i]))
                for i, o in enumerate(orders)
            ],
            stock,
            start,
        )
        marginal = _divide(
            [n - regular[i] for i, n in enumerate(spot)], stock - sum(regular), start
        )
        result = []
        for i, o in enumerate(orders):
            sold = used[i] + protected[i] + regular[i] + marginal[i]
            payment = min(o.wallet, sold * self.price)
            expense = sold * cost - used[i] * self.raw
            if expense > o.cash or payment < self.minimum * sold or used[i] > o.owned:
                raise AssertionError("unfunded sale")
            affordable = self.affordable(o)
            result.append(
                Sale(
                    sold,
                    used[i],
                    payment,
                    sold * self.price - payment,
                    expense,
                    o.lots - affordable,
                    affordable - ready[i],
                    ready[i] - sold,
                )
            )
        return result


def storage_limit(capacity: int, collection: int, urgent: int) -> int:
    """Scale the target, never erase physical stock above the reduced target."""
    return capacity if urgent <= collection else capacity * collection // urgent


def replenish(
    demand: list[int], owned: list[int], *, supply: int, stock: int, storage: int, start: int = 0
) -> list[int]:
    """Buy only from today's residual spot stock for next round's funded shortfall."""
    missing = [max(0, n - held) for n, held in zip(demand, owned, strict=True)]
    limit = max(0, min(sum(missing) - supply, stock, storage - sum(owned)))
    return _divide(missing, limit, start)


def pace(collection: int, urgent: int, sold: int, target: int, bps: int) -> tuple[int, int]:
    """Never slow the affordable funding of existing rights and the protected floor."""
    priority = min(collection, max(0, urgent))
    deferred = (collection - priority) * (target - sold) * bps // (target * 10000)
    return priority, deferred


class Controls(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    storage: int = Field(12, strict=True, ge=0, le=1_000_000)
    discount_bps: int = Field(2000, strict=True, ge=0, le=10000)
    pace_bps: int = Field(10000, strict=True, ge=0, le=10000)


class BatchOrder(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    producer_id: UUID
    buyer_id: UUID
    lots: int = Field(strict=True, gt=0, le=1_000_000)
    owned: int = Field(0, strict=True, ge=0, le=1_000_000)


class CoordinationRequest(Controls):
    price: Decimal = Field(gt=0, max_digits=38, decimal_places=12)
    raw: Decimal = Field(gt=0, max_digits=38, decimal_places=12)
    wage: Decimal = Field(gt=0, max_digits=38, decimal_places=12)
    stock: int = Field(strict=True, ge=0, le=1_000_000)
    supply: int = Field(strict=True, ge=0, le=1_000_000)
    orders: list[BatchOrder] = Field(min_length=1, max_length=100)


@dataclass(frozen=True)
class BatchDecision:
    producer_id: str
    buyer_id: str
    sold: int
    payment: Decimal
    discount: Decimal
    expense: Decimal
    used: int
    bought: int
    owned: int
    buy_gap: int
    finance_gap: int
    material_gap: int


@dataclass(frozen=True)
class BudgetDecision:
    member_id: str
    spend: Decimal
    next_order: Decimal
    buffer: Decimal
    before: Decimal
    premium: Decimal
    free: Decimal


@dataclass(frozen=True)
class CoordinationPlan:
    storage_limit: int
    produced: int
    stock: int
    bought: int
    discount: Decimal
    urgent: Decimal
    deferred: Decimal
    proposed: Decimal
    unfunded: Decimal
    orders: list[BatchDecision]
    members: list[BudgetDecision]


def coordinate(
    plan: FundingPlan,
    request: CoordinationRequest,
    reserve_bps: int,
    scale: int,
    *,
    locked: dict[str, int] | None = None,
    carrying: int = 0,
) -> CoordinationPlan:
    """Apply a hypothetical round to signed limits without crediting any future receipts."""
    with localcontext(prec=80):
        return _coordinate(plan, request, reserve_bps, scale, locked=locked, carrying=carrying)


def _coordinate(
    plan: FundingPlan,
    request: CoordinationRequest,
    reserve_bps: int,
    scale: int,
    *,
    locked: dict[str, int] | None = None,
    carrying: int = 0,
) -> CoordinationPlan:
    def ticks(v: Decimal) -> int:
        return units(v, scale)

    def money(n: int) -> Decimal:
        return Decimal(n).scaleb(-scale)

    market = Market(
        ticks(request.price), ticks(request.raw), ticks(request.wage), request.discount_bps
    )
    orders = request.orders
    producers = [str(o.producer_id) for o in orders]
    buyers = [str(o.buyer_id) for o in orders]
    owned = [o.owned for o in orders]
    available = {
        m.member_id: max(0, ticks(m.spare) - ticks(m.committed)) if not m.blocked else 0
        for m in plan.members
    }
    if (
        len(set(producers)) != len(orders)
        or sum(owned) > request.storage
        or any(
            p == b or p not in available or b not in available
            for p, b in zip(producers, buyers, strict=True)
        )
    ):
        raise risk_error("LIQUIDITY_INVALID")
    # Conservatively protect a full incremental weekly reserve even if peaks differ.
    room = {k: v * 10000 // (10000 + reserve_bps) for k, v in available.items()}

    def offers(balances: dict[str, int]) -> list[Offer]:
        # Earmark buyer budgets in explicit request order, then production in the same wallets.
        free = balances.copy()
        budgets = []
        for i, b in enumerate(buyers):
            amount = min(free[b], orders[i].lots * market.price)
            free[b] -= amount
            budgets.append(amount)
        return [
            Offer(o.lots, budgets[i], free[producers[i]], owned[i]) for i, o in enumerate(orders)
        ]

    urgent_need = max(0, ticks(plan.shortfall) - ticks(plan.shock) - ticks(plan.pending))
    limit = storage_limit(request.storage, ticks(plan.proposed), urgent_need)
    costly = carrying > 0 and carrying >= market.price - market.raw - market.wage
    sales = market.sell(offers(room), request.stock, hold=0 if costly else limit)
    remaining = room.copy()
    stock = request.stock
    for i, s in enumerate(sales):
        remaining[buyers[i]] -= s.revenue
        remaining[producers[i]] -= s.cost
        stock -= s.sold - s.used
        owned[i] -= s.used
    # The funded order takes precedence. Optional inventory must leave enough
    # contribution capacity for the floor and eligible claims after that order.
    weights = {m.member_id: ticks(m.weight) for m in plan.members}

    def capacities(expenses: dict[str, int]) -> dict[str, int]:
        result = {}
        for m in plan.members:
            k = m.member_id
            expense = expenses[k] + reserve_units(expenses[k], reserve_bps)
            cap = (ticks(m.spare) - expense) * plan.cap_bps // 10000 - ticks(m.committed)
            result[k] = max(0, min(ticks(m.capacity), cap))
        return result

    expense_now = {k: room[k] - v for k, v in remaining.items()}
    floors = capped_split(weights, capacities(expense_now), min(urgent_need, ticks(plan.proposed)))
    future_cash = remaining.copy()
    for m in plan.members:
        k = m.member_id
        if floors[k]:
            minimum = (10000 * (floors[k] + ticks(m.committed)) + plan.cap_bps - 1) // plan.cap_bps
            spendable = (ticks(m.spare) - minimum) * 10000 // (10000 + reserve_bps)
            future_cash[k] = min(remaining[k], spendable - expense_now[k])
    future = offers(future_cash)
    needs = [market.ready(o) for o in future]
    protected = dict.fromkeys(available, 0)
    limit = storage_limit(request.storage, sum(floors.values()), urgent_need)
    if costly:
        limit = 0
    bought = replenish(needs, owned, supply=request.supply, stock=stock, storage=limit)
    decisions = []
    for i, s in enumerate(sales):
        purchase = bought[i] * market.raw
        remaining[producers[i]] -= purchase
        # Preserve matching buyers and wages for paid stock. Do not count prospective sales.
        held = min(needs[i], owned[i] + bought[i])
        if locked is not None:
            locked[producers[i]] = held
        protected[buyers[i]] += min(future[i].wallet, held * market.price)
        protected[producers[i]] += held * market.wage
        decisions.append(
            BatchDecision(
                producers[i],
                buyers[i],
                s.sold,
                money(s.revenue),
                money(s.discount),
                money(s.cost + purchase),
                s.used,
                bought[i],
                owned[i] + bought[i],
                s.buy_gap,
                s.finance_gap,
                s.material_gap,
            )
        )

    spend = {k: room[k] - v for k, v in remaining.items()}
    buffers = {k: reserve_units(v + protected[k], reserve_bps) for k, v in spend.items()}
    caps = capacities({k: spend[k] + protected[k] for k in spend})
    sold = sum(s.sold for s in sales)
    total = min(ticks(plan.proposed), sum(caps.values()))
    urgent, deferred = pace(
        total,
        urgent_need,
        sold,
        sum(o.lots for o in orders),
        request.pace_bps,
    )
    if urgent < sum(floors.values()):
        raise AssertionError("discretionary inventory displaced pending claims")
    shares = capped_split(weights, caps, total - deferred)
    rows = []
    for m in plan.members:
        k = m.member_id
        free = available[k] - spend[k] - protected[k] - buffers[k] - shares[k]
        if free < 0:
            raise AssertionError("spent a member balance twice")
        rows.append(
            BudgetDecision(
                k,
                money(spend[k]),
                money(protected[k]),
                money(buffers[k]),
                m.amount,
                money(shares[k]),
                money(free),
            )
        )
    return CoordinationPlan(
        limit,
        sold,
        stock - sum(bought),
        sum(bought),
        money(sum(s.discount for s in sales)),
        money(urgent),
        money(deferred),
        money(total - deferred),
        plan.shortfall - money(total - deferred),
        decisions,
        rows,
    )
