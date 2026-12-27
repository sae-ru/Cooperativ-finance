"""Private, read-only residual supply plan built on the funded primary round."""

from dataclasses import asdict, dataclass, replace
from decimal import Decimal, localcontext
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from cooperative_clearing.modules.risk.domain.adaptive_sharing import BenefitDecision, Conditions
from cooperative_clearing.modules.risk.domain.cash_forecast import reserve_units
from cooperative_clearing.modules.risk.domain.coordination import (
    CoordinationPlan,
    CoordinationRequest,
    coordinate,
)
from cooperative_clearing.modules.risk.domain.gain_sharing import (
    Participant,
    ShareLine,
    SharingRules,
    SharingTotals,
    distribute,
)
from cooperative_clearing.modules.risk.domain.insurance import units
from cooperative_clearing.modules.risk.domain.premiums import FundingPlan
from cooperative_clearing.modules.risk.domain.redistribution import (
    Job,
    Link,
    Move,
    Position,
    Terms,
    optimize,
)
from cooperative_clearing.modules.risk.domain.types import risk_error

Charge = Annotated[Decimal, Field(ge=0, max_digits=38, decimal_places=12)]
Lots = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]


class SourceOffer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    member_id: UUID
    idle_stock: Lots = 0
    release: Lots = 0
    capacity: Lots = 0
    loss_limit: Charge = Decimal(0)


class SupplyLink(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_id: UUID
    producer_id: UUID
    transfer: bool = Field(False, strict=True)
    substitute: bool = Field(False, strict=True)


class RoutingRequest(CoordinationRequest):
    sharing: SharingRules | None = Field(None, exclude_if=lambda v: v is None)
    storage_cost: Charge
    freight: Charge
    transfer_price: Charge
    sources: list[SourceOffer] = Field(max_length=100)
    links: list[SupplyLink] = Field(max_length=32)


@dataclass(frozen=True)
class MemberOutcome:
    member_id: str
    locked: int
    owned: int
    spent: Decimal
    received: Decimal
    paid: Decimal
    unpaid: Decimal
    free_after: Decimal
    delta: Decimal
    loss: Decimal
    limit: Decimal
    sharing: Annotated[ShareLine[Decimal] | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class RoutingPlan:
    baseline: CoordinationPlan
    produced: int
    filled: int
    unrestricted: int
    transferred: int
    replaced: int
    spot_used: int
    storage_before: Decimal
    storage: Decimal
    freight: Decimal
    unpaid: Decimal
    optimal: bool
    unrestricted_optimal: bool
    moves: list[Move]
    members: list[MemberOutcome]
    sharing: Annotated[SharingTotals[Decimal] | None, Field(exclude_if=lambda v: v is None)] = None
    dynamic: Annotated[BenefitDecision[Decimal] | None, Field(exclude_if=lambda v: v is None)] = (
        None
    )


def redistribute(
    plan: FundingPlan, request: RoutingRequest, reserve_bps: int, scale: int
) -> RoutingPlan:
    with localcontext(prec=80):
        return _preview(plan, request, reserve_bps, scale)


def _preview(
    plan: FundingPlan, request: RoutingRequest, reserve_bps: int, scale: int
) -> RoutingPlan:
    def ticks(value: Decimal) -> int:
        return units(value, scale)

    def money(n: int) -> Decimal:
        return Decimal(n).scaleb(-scale)

    terms = Terms(
        ticks(request.price),
        ticks(request.raw),
        ticks(request.wage),
        ticks(request.storage_cost),
        ticks(request.freight),
        ticks(request.transfer_price),
    )
    lines = {m.member_id: m for m in plan.members}
    sources = {str(o.member_id): o for o in request.sources}
    buyers = {str(o.producer_id): str(o.buyer_id) for o in request.orders}
    idle = sum(o.idle_stock for o in request.sources)
    if (
        len(sources) != len(request.sources)
        or not sources.keys() <= lines.keys()
        or any(s.idle_stock and k in buyers for k, s in sources.items())
        or idle > request.storage
    ):
        raise risk_error("LIQUIDITY_INVALID")
    links = []
    seen = set()
    for edge in request.links:
        source, producer = str(edge.source_id), str(edge.producer_id)
        if (
            source not in sources
            or producer not in buyers
            or source in (producer, buyers[producer])
            or (source, producer) in seen
            or not (edge.transfer or edge.substitute)
        ):
            raise risk_error("LIQUIDITY_INVALID")
        seen.add((source, producer))
        links.append(Link(source, producer, edge.transfer, edge.substitute))

    # Idle inputs occupy real storage, but are never a second copy of an order's inputs.
    locked: dict[str, int] = {}
    base = coordinate(
        plan,
        request.model_copy(update={"storage": request.storage - idle}),
        reserve_bps,
        scale,
        locked=locked,
        carrying=terms.storage,
    )
    owned = {o.producer_id: o.owned for o in base.orders}
    jobs = [Job(o.producer_id, o.buyer_id, o.finance_gap + o.material_gap) for o in base.orders]
    positions = {}
    for b in base.members:
        k = b.member_id
        line = lines[k]
        offer = sources.get(k)
        quantity = owned.get(k, offer.idle_stock if offer else 0)
        # Preserve the approved contribution as a fraction of post-expense cash,
        # as well as its nominal amount and the incremental weekly buffer.
        committed = ticks(line.committed) + ticks(b.premium)
        floor = (
            (committed * 10000 + plan.cap_bps - 1) // plan.cap_bps if plan.cap_bps else committed
        )
        room = max(0, ticks(b.free) - max(0, floor - committed))
        release = (
            min(offer.release, quantity - locked.get(k, 0)) if offer and not line.blocked else 0
        )
        positions[k] = Position(
            room * 10000 // (10000 + reserve_bps),
            quantity,
            release,
            offer.capacity if offer else 0,
            ticks(offer.loss_limit) if offer else 0,
        )
    # A buyer may commit the same wallet to several orders. Protect it once.
    rules = request.sharing
    households = set(buyers.values())
    routing_cash = positions.copy()
    floors = {}
    if rules:
        for k in households:
            original = positions[k]
            unencumbered = max(0, original.cash - original.owned * terms.storage)
            floors[k] = rules.floor(terms.price, unencumbered)
            routing_cash[k] = replace(original, cash=original.cash - floors[k])
    safe = optimize(terms, routing_cash, jobs, base.stock, links)
    trial = optimize(terms, routing_cash, jobs, base.stock, links, enforce=False)
    dynamic = None
    settlement = None
    summaries = {}
    if rules:
        # The primary order book and suppliers actually called upon participate.
        # Merely listing an unused offer creates no dividend entitlement.
        parties = households | set(buyers) | {move.source for move in safe.moves}
        participants = {}
        budgets = {b.member_id: b for b in base.members}
        postponed = 0
        if rules.adaptive and any(floors.values()):
            unrestricted_wallet = optimize(terms, positions, jobs, base.stock, links)
            postponed = max(0, unrestricted_wallet.filled - safe.filled)
        fulfilled = dict.fromkeys(buyers, 0)
        for move in safe.moves:
            fulfilled[move.producer] += move.lots
        finance = {
            o.producer_id: max(0, o.finance_gap - max(0, fulfilled[o.producer_id] - o.material_gap))
            for o in base.orders
        }
        missing_buyers = {
            o.buyer_id
            for o in base.orders
            if o.buy_gap + o.finance_gap + o.material_gap > fulfilled[o.producer_id]
        }

        for k in parties:
            previous = positions[k]
            change = safe.changes[k]
            earnings = change.delta - (previous.owned - change.owned) * terms.storage
            free = 0 if change.unpaid or lines[k].blocked else change.received
            wallet = previous.cash - change.spent - change.paid if k in households else None
            b = budgets[k]
            expense = change.spent + change.paid
            headroom = max(0, previous.cash - expense)
            cost = terms.wage + (0 if change.owned else terms.raw)
            base_for_cap = max(
                0,
                ticks(lines[k].spare)
                - ticks(b.spend)
                - ticks(b.next_order)
                - ticks(b.buffer)
                - expense
                - reserve_units(expense, reserve_bps)
                + change.received,
            )
            participants[k] = Participant(
                earnings,
                change.delta,
                free,
                wallet,
                floors.get(k, 0),
                buyer_need=max(0, terms.price - headroom) if k in missing_buyers else 0,
                maker_need=max(0, cost - headroom) if finance.get(k) else 0,
                premium_base=base_for_cap,
                premium=ticks(lines[k].committed) + ticks(b.premium),
            )
        conditions = Conditions(
            sum(o.lots for o in request.orders),
            sum(o.buy_gap for o in base.orders),
            sum(finance.values()),
            postponed,
            max(
                0,
                ticks(plan.shortfall)
                - ticks(plan.above_target)
                - ticks(plan.pending)
                - ticks(base.proposed),
            ),
            max(0, ticks(plan.proposed) - ticks(base.proposed)),
            plan.cap_bps,
        )
        result = distribute(rules, terms.price, participants, conditions=conditions)
        if result.dynamic:
            a = result.dynamic
            dynamic = BenefitDecision(
                money(a.target),
                a.rate_bps,
                a.postponed,
                money(a.fund_gap),
                money(a.premium_room),
                money(a.insurance),
                money(a.buyer_support),
                money(a.maker_support),
            )
        settlement = SharingTotals[Decimal](
            **{k: money(n) for k, n in asdict(result.totals).items()}
        )
        summaries = {
            k: ShareLine[Decimal](
                **{key: money(n) for key, n in asdict(line).items() if n is not None}
            )
            for k, line in result.lines.items()
        }
    members = []
    for b in base.members:
        k = b.member_id
        c = safe.changes[k]
        out = c.spent + c.paid
        members.append(
            MemberOutcome(
                k,
                locked.get(k, 0),
                c.owned,
                money(c.spent),
                money(c.received),
                money(c.paid),
                money(c.unpaid),
                b.free - money(out + reserve_units(out, reserve_bps)),
                money(c.delta),
                money(c.loss),
                money(positions[k].limit),
                summaries.get(k),
            )
        )
    return RoutingPlan(
        base,
        base.produced + safe.filled,
        safe.filled,
        trial.filled,
        safe.filled - safe.replaced,
        safe.replaced,
        safe.spot,
        money(terms.storage * sum(p.owned for p in positions.values())),
        money(safe.storage),
        money(safe.freight),
        money(sum(c.unpaid for c in safe.changes.values())),
        safe.optimal,
        trial.optimal,
        safe.moves,
        members,
        settlement,
        dynamic,
    )
