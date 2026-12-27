"""Three funded production cycles on a closed payment calendar, without new purchasing power."""

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from itertools import combinations
from typing import Annotated

from pydantic import Field

from cooperative_clearing.modules.clearing.domain.arrears import settle_period
from cooperative_clearing.modules.clearing.domain.early_warning import ZERO, Payment
from cooperative_clearing.modules.risk.domain.chain import (
    BuyingPower,
    Chain,
    Constraint,
    LocalPeriod,
    allocate,
)
from cooperative_clearing.modules.risk.domain.demand import MAX_ORDERS, payment_late
from cooperative_clearing.modules.risk.domain.production import (
    Amount,
    Code,
    Input,
    Job,
    Material,
    Order,
    Positive,
    Shift,
    make_batch,
)
from cooperative_clearing.modules.risk.domain.types import risk_error

CYCLES = 3
DAYS = 28
ESCROW = "cycle/escrow"
BasisPoints = Annotated[int, Field(strict=True, ge=0, le=10000)]


class Stages(Input):
    start_bps: BasisPoints
    work_bps: BasisPoints
    cover_bps: BasisPoints
    pledges: dict[str, Positive] = Field(max_length=24)

    def validate_parties(self, excluded: set[str], scale: int) -> None:
        quantum = Decimal(1).scaleb(-scale)
        if (
            self.start_bps + self.work_bps > 10000
            or bool(self.cover_bps) != bool(self.pledges)
            or self.pledges.keys() & excluded
            or any(not k or v != v.quantize(quantum) for k, v in self.pledges.items())
        ):
            raise risk_error("STAGES_INVALID")


@dataclass(frozen=True, slots=True)
class Funding:
    start: Decimal
    work: Decimal
    held: Decimal
    own_start: Decimal
    own_work: Decimal
    draw_start: Decimal
    draw_work: Decimal


class Restock(Input):
    return_bps: BasisPoints
    price: Amount
    limit: Amount
    lead_days: int = Field(strict=True, ge=0, le=84)


class CycleTerms(Input):
    materials: list[Material] = Field(min_length=1, max_length=24)
    shift: Shift
    job: Job
    restock: dict[Code, Restock] = Field(min_length=1, max_length=24)
    wear_per_minute: Amount
    repeat_capacity: Positive
    advance_bps: BasisPoints
    own_limit: Amount
    line_limit: Amount
    fee_bps: BasisPoints
    chain: Chain | None = None
    stages: Stages | None = None
    require_buffer: bool = Field(default=False, strict=True)


@dataclass(frozen=True, slots=True)
class Market:
    maker: str
    carrier: str
    capacity: Decimal
    dispatch: int
    delivery: int
    due: int
    scale: int
    product_scale: int = 12
    divisible: bool = True


@dataclass(frozen=True, slots=True)
class Bid:
    buyer: str
    quantity: Decimal
    goods: Decimal
    freight: Decimal
    budget: Decimal


@dataclass(frozen=True, slots=True)
class Renewal:
    code: str
    unit: str
    opening: Decimal
    initial_purchase: Decimal
    used: Decimal
    returned: Decimal
    purchased: Decimal
    ordered: date | None
    arrival: date | None
    closing: Decimal
    cost: Decimal


@dataclass(frozen=True, slots=True)
class CyclePeriod:
    number: int
    production: date
    sale: date
    through: date
    materials: list[Renewal]
    goods: Decimal
    freight: Decimal
    outlay: Decimal
    initial_cost: Decimal
    restock_cost: Decimal
    wear: Decimal
    advance: Decimal
    own: Decimal
    draw: Decimal
    repaid: Decimal
    fee: Decimal
    margin: Decimal
    arrears: Decimal
    funds: Decimal
    cumulative_external: Decimal
    cumulative_wear: Decimal
    local: LocalPeriod | None = None
    funding: Funding | None = None


@dataclass(frozen=True, slots=True)
class Programme:
    buyers: list[str]
    volume: Decimal
    sales: Decimal
    margin: Decimal
    peak_draw: Decimal
    financing_fees: Decimal
    next_buyer_gap: Decimal
    next_start_gap: Decimal
    avoided: Decimal
    periods: list[CyclePeriod]
    closing: dict[str, Decimal]


@dataclass(frozen=True, slots=True)
class Failure:
    buyers: list[str]
    reason: str
    period: int
    shortage: Decimal = ZERO
    resource: str | None = None


@dataclass(frozen=True)
class Search:
    baseline: list[Decimal]
    eligible: list[Programme]
    checked: int
    blocked: dict[str, int]
    example: Failure | None
    trial: "_Trial" = field(repr=False, compare=False)
    bids: tuple[Bid, ...] = field(repr=False, compare=False)

    @property
    def best(self) -> Programme | None:
        return self.eligible[0] if self.eligible else None


@dataclass
class _Book:
    cash: dict[str, Decimal]
    unpaid: list[Payment] = field(default_factory=list)
    flows: dict[str, list[tuple[date, Decimal]]] = field(default_factory=dict)

    def close(self, rows: list[Payment], start: date, end: date | None = None) -> Decimal:
        settlement = settle_period(
            self.unpaid + rows,
            self.cash,
            start,
            end or start + timedelta(days=DAYS - 1),
            set(),
            payments_by_day=self.flows,
        )
        self.cash = settlement.cash
        self.unpaid = settlement.unpaid
        if self.cash.pop(ESCROW, ZERO) or any(p.payer == ESCROW for p in self.unpaid):
            raise risk_error("CYCLE_BALANCE", 409)
        return sum((p.amount for p in self.unpaid), ZERO)


@dataclass(frozen=True)
class _Trial:
    start: date
    calendar: list[list[Payment]]
    opening: dict[str, Decimal]
    market: Market
    terms: CycleTerms
    lender: str | None
    scales: dict[str, int]
    inputs: dict[str, Material]
    reference: _Book
    baseline: list[Decimal]

    def money(self, n: Decimal) -> Decimal:
        return n.quantize(Decimal(1).scaleb(-self.market.scale), rounding=ROUND_CEILING)

    def renew(
        self,
        parts: dict[str, Decimal],
        stock: dict[str, Decimal],
        start: date,
        period: int,
        buyers: list[str],
    ) -> list[Renewal] | Failure:
        result = []
        for code, amount in sorted(parts.items()):
            rule = self.terms.restock[code]
            physical = Decimal(1).scaleb(-self.scales.get(code, 12))
            opening = stock[code]
            build = max(ZERO, amount - opening)
            recovered = (amount * rule.return_bps / 10000).quantize(physical, rounding=ROUND_FLOOR)
            replace = amount - recovered
            if build + replace > rule.limit:
                return Failure(buyers, "supply", period, build + replace - rule.limit, code)
            if build and rule.lead_days >= self.terms.job.day:
                return Failure(buyers, "initial_stock", period, build, code)
            if replace and rule.lead_days >= DAYS:
                return Failure(
                    buyers, "lead_time", period, Decimal(rule.lead_days - DAYS + 1), code
                )
            # A slow replacement shipment must be ordered and paid at entry.
            offset = self.market.due + 1 if self.market.due + 1 + rule.lead_days < DAYS else 0
            ordered = start + timedelta(days=offset) if replace else None
            arrival = ordered + timedelta(days=rule.lead_days) if ordered else None
            stock[code] = opening + build - amount + recovered + replace
            if stock[code] < max(opening, amount):
                raise risk_error("CYCLE_BALANCE", 409)
            result.append(
                Renewal(
                    code,
                    self.inputs[code].unit,
                    opening,
                    build,
                    amount,
                    recovered,
                    replace,
                    ordered,
                    arrival,
                    stock[code],
                    self.money(replace * rule.price),
                )
            )
        return result

    def advance_cap(self, bids: tuple[Bid, ...]) -> Decimal:
        return sum(
            (
                (b.goods * self.terms.advance_bps / 10000).quantize(
                    Decimal(1).scaleb(-self.market.scale), rounding=ROUND_FLOOR
                )
                for b in bids
            ),
            ZERO,
        )

    def funding(
        self, need: Decimal, advance_cap: Decimal, cash: dict[str, Decimal], early: Decimal
    ) -> tuple[Decimal, Decimal, Decimal, Decimal, Funding | None]:
        target = min(advance_cap, need)
        advance = target
        stages = self.terms.stages
        if stages:
            quantum = Decimal(1).scaleb(-self.market.scale)
            first = (target * stages.start_bps / 10000).quantize(quantum, rounding=ROUND_FLOOR)
            cap = (target * (stages.start_bps + stages.work_bps) / 10000).quantize(
                quantum, rounding=ROUND_FLOOR
            )
            # A later milestone cannot retroactively pay for earlier inputs.
            work = min(need - early, cap - first)
            advance = first + work
        own = min(need - advance, self.terms.own_limit, cash[self.market.maker])
        draw = need - advance - own
        available = min(self.terms.line_limit, cash[self.lender]) if self.lender else ZERO
        stages_plan = None
        if stages:
            before = max(ZERO, early - first)
            own_start = min(own, before)
            draw_start = before - own_start
            stages_plan = Funding(
                first,
                work,
                target - advance,
                own_start,
                own - own_start,
                draw_start,
                draw - draw_start,
            )
        return advance, own, draw, max(ZERO, draw - available), stages_plan

    def gaps(
        self,
        bids: tuple[Bid, ...],
        period: CyclePeriod,
        cash: dict[str, Decimal],
        peak: Decimal | None = None,
    ) -> tuple[Decimal, Decimal]:
        """Separate shortfalls for another order and for another production run."""
        buyer_gap = sum((max(ZERO, b.goods + b.freight - cash[b.buyer]) for b in bids), ZERO)
        need = period.advance + period.own + period.draw
        target = period.advance + (period.funding.held if period.funding else ZERO)
        _, _, draw, start_gap, _ = self.funding(need, target, cash, need - period.outlay)
        if peak is not None:
            start_gap = max(start_gap, draw - peak)
        if self.terms.stages:
            start_gap += sum(
                (max(ZERO, value - cash[key]) for key, value in self.terms.stages.pledges.items()),
                ZERO,
            )
        return buyer_gap, start_gap

    def post(
        self,
        book: _Book,
        bids: tuple[Bid, ...],
        p: CyclePeriod,
        rows: list[Payment],
        unspent: dict[str, Decimal] | None = None,
        *,
        compensation: dict[str, Decimal] | None = None,
        payouts: list[tuple[str, Decimal, date]] | None = None,
        cancel_late: bool = False,
        extra: list[tuple[str, Decimal, date]] | None = None,
    ) -> Decimal:
        """Release only funded receipts on their respective settlement dates."""
        m = self.market
        start = p.through - timedelta(days=DAYS - 1)
        for b in bids:
            book.cash[b.buyer] -= b.goods + b.freight
        book.cash[m.maker] -= p.own
        releases: list[tuple[str, Decimal, date]] = []
        if self.terms.stages:
            for sponsor, pledge in sorted(self.terms.stages.pledges.items()):
                book.cash[sponsor] -= pledge
                used = (compensation or {}).get(sponsor, ZERO)
                if not ZERO <= used <= pledge:
                    raise risk_error("CYCLE_BALANCE", 409)
                releases.append((sponsor, pledge - used, p.through))
        if p.local:
            releases.extend((key, v, p.production) for key, v in p.local.wages.items())
            releases.extend(
                (s.member_id, s.income, s.arrival)
                for s in p.local.steps
                if (unspent is None and not cancel_late) or s.ordered == start
            )
        if self.lender and p.draw:
            book.cash[self.lender] -= p.draw
        delivery = start + timedelta(days=m.delivery)
        if payouts is not None:
            releases.extend(payouts)
        elif unspent is not None:
            releases.extend((key, v, delivery) for key, v in unspent.items())
        else:
            if self.lender and p.draw:
                releases.append((self.lender, p.draw + p.fee, p.sale))
            if p.freight:
                releases.append((m.carrier, p.freight, delivery))
            late = sum((r.cost for r in p.materials if r.ordered and r.ordered > start), ZERO)
            net = p.goods - p.advance - late - p.wear - p.draw - p.fee
            releases.append((m.maker, net, p.sale))
        if extra:
            releases.extend(extra)
        book.cash[ESCROW] = sum((x[1] for x in releases), ZERO)
        scheduled = [
            Payment(f"cycle/{p.number}/{i}", ESCROW, party, day, amount, False, False)
            for i, (party, amount, day) in enumerate(releases)
            if amount
        ]
        return book.close(rows + scheduled, start)

    def attempt(self, bids: tuple[Bid, ...]) -> Programme | Failure:
        buyers = [b.buyer for b in bids]
        t, m = self.terms, self.market
        quantity = sum((b.quantity for b in bids), ZERO)
        goods = sum((b.goods for b in bids), ZERO)
        freight = sum((b.freight for b in bids), ZERO)
        cap = min(m.capacity, t.repeat_capacity)
        if quantity > cap:
            return Failure(buyers, "capacity", 1, quantity - cap)
        for b in bids:
            need = (b.goods + b.freight) * CYCLES
            if need > b.budget:
                return Failure(buyers, "budget", 1, need - b.budget, b.buyer)
        if t.job.day - 1 > m.dispatch:
            return Failure(buyers, "dispatch", 1)
        # Test the aggregate physical quantity before costing. Subsets can fail
        # precision individually yet form a measurable batch together.
        for code, rate in sorted(t.job.parts.items()):
            amount = rate * quantity
            if amount != amount.quantize(Decimal(1).scaleb(-self.scales.get(code, 12))):
                return Failure(buyers, "precision", 1, ZERO, code)
        order = Order("pool", m.maker, m.maker, quantity, goods, (self.start, self.start))
        batch = make_batch(order, t.job, t.shift, self.inputs, self.start, m.scale)
        if batch.minutes > t.shift.minutes - t.shift.booked:
            return Failure(
                buyers,
                "equipment",
                1,
                Decimal(batch.minutes + t.shift.booked - t.shift.minutes),
                t.shift.code,
            )
        wear = self.money(batch.minutes * t.wear_per_minute)
        advance_cap = self.advance_cap(bids)
        book = _Book(self.opening.copy())
        stock = {k: r.stock - r.booked for k, r in self.inputs.items()}
        periods = []
        external = reserved = ZERO
        for index, rows in enumerate(self.calendar):
            number = index + 1
            start = self.start + timedelta(days=index * DAYS)
            last = start + timedelta(days=DAYS - 1)
            sale = start + timedelta(days=m.due)
            materials = self.renew(batch.parts, stock, start, number, buyers)
            if isinstance(materials, Failure):
                return materials
            build = sum(
                (self.money(r.initial_purchase * t.restock[r.code].price) for r in materials), ZERO
            )
            purchases = sum((r.cost for r in materials), ZERO)
            early = sum((r.cost for r in materials if r.ordered == start), ZERO)
            local = allocate(
                t, m.maker, start, quantity, m.scale, materials, build + batch.outlay + purchases
            )
            if isinstance(local, Constraint):
                return Failure(buyers, local.reason, number, local.shortage, local.resource)
            need = build + batch.outlay + early
            if t.stages:
                for sponsor, pledge in sorted(t.stages.pledges.items()):
                    if book.cash[sponsor] < pledge:
                        return Failure(
                            buyers, "pledge", number, pledge - book.cash[sponsor], sponsor
                        )
            advance, own, draw, gap, funding = self.funding(
                need, advance_cap, book.cash, build + early
            )
            if gap:
                return Failure(buyers, "finance", number, gap, self.lender)
            fee = self.money(draw * t.fee_bps / 10000)
            margin = goods - batch.outlay - purchases - wear - fee
            # Existing raw material has an opportunity cost even if replacement gets cheaper.
            input_value = sum(
                (self.money(r.purchased * self.inputs[r.code].price) for r in materials), ZERO
            )
            if margin <= 0 or margin + purchases < input_value:
                return Failure(
                    buyers, "margin", number, max(-margin, input_value - purchases - margin)
                )
            for b in bids:
                payment = b.goods + b.freight
                if book.cash[b.buyer] < payment:
                    return Failure(
                        buyers, "buyer_cash", number, payment - book.cash[b.buyer], b.buyer
                    )
            net = goods - advance - (purchases - early) - wear - draw - fee
            if net < 0:
                return Failure(buyers, "repayment", number, -net)
            external += local.external if local else build + batch.outlay + purchases
            reserved += wear
            p = CyclePeriod(
                number,
                batch.day + timedelta(days=index * DAYS),
                sale,
                last,
                materials,
                goods,
                freight,
                batch.outlay,
                build,
                purchases,
                wear,
                advance,
                own,
                draw,
                draw,
                fee,
                margin,
                ZERO,
                ZERO,
                external,
                reserved,
                local,
                funding,
            )
            opening = {b.buyer: book.cash[b.buyer] for b in bids}
            arrears = self.post(book, bids, p, rows)
            funds = sum(book.cash.values(), ZERO)
            if funds + external + reserved != sum(self.opening.values(), ZERO):
                raise risk_error("CYCLE_BALANCE", 409)
            if local:
                for b in bids:
                    key = b.buyer
                    income = local.wages.get(key, ZERO) + sum(
                        (s.income for s in local.steps if s.member_id == key), ZERO
                    )
                    hauling = freight if m.carrier == key else ZERO
                    spent = b.goods + b.freight
                    closing = book.cash[key]
                    local.buyers.append(
                        BuyingPower(
                            key,
                            opening[key],
                            spent,
                            income,
                            hauling,
                            closing - opening[key] + spent - income - hauling,
                            closing,
                            max(ZERO, spent - closing),
                        )
                    )
            for key, baseline in self.reference.flows.items():
                if baseline[0][0] > last:
                    continue
                expected = [e for e in baseline if e[0] <= last]
                if payment_late(expected, book.flows.get(key, [])):
                    return Failure(buyers, "delay", number)
            periods.append(replace(p, arrears=arrears, funds=funds))
        margin = sum((p.margin for p in periods), ZERO)
        if margin < periods[0].initial_cost:
            return Failure(buyers, "investment", CYCLES, periods[0].initial_cost - margin)
        # A liquidity check at the horizon, without extending contracts, sales
        # or budgets. A surplus at one buyer cannot cover another buyer's gap.
        buyer_gap, start_gap = self.gaps(bids, periods[-1], book.cash)
        if t.require_buffer:
            if buyer_gap:
                return Failure(buyers, "buyer_buffer", CYCLES, buyer_gap)
            if start_gap:
                return Failure(buyers, "start_buffer", CYCLES, start_gap)
        return Programme(
            buyers,
            quantity * CYCLES,
            goods * CYCLES,
            margin,
            max(p.draw for p in periods),
            sum((p.fee for p in periods), ZERO),
            buyer_gap,
            start_gap,
            self.baseline[-1] - periods[-1].arrears,
            periods,
            book.cash,
        )


def evaluate(
    contracts: list[Payment],
    bids: list[Bid],
    cash: dict[str, Decimal],
    start: date,
    market: Market,
    terms: CycleTerms,
    lender: str | None,
    scales: dict[str, int],
) -> Search:
    """Exact search over distinct groups of buyers for one repeatable batch."""
    with localcontext(prec=112):
        buyers = {b.buyer for b in bids}
        inputs = {r.code: r for r in terms.materials}
        lots = [r.lot_id for r in terms.materials if r.lot_id is not None]
        actors = {market.maker, market.carrier} | buyers | set(cash)
        if lender:
            actors.add(lender)
        actors.update(p.payer for p in contracts)
        actors.update(p.recipient for p in contracts)
        if (
            not 1 <= len(bids) <= MAX_ORDERS
            or len(buyers) != len(bids)
            or market.maker in buyers
            or ESCROW in actors
            or any(p.key.startswith("cycle/") for p in contracts)
            or not 0 <= market.scale <= 12
            or not 0 <= market.product_scale <= 12
            or not 0 <= market.dispatch <= market.delivery <= market.due < DAYS
            or any(not x.is_finite() or x < 0 for x in cash.values())
            or any(
                b.quantity <= 0
                or b.goods <= 0
                or b.freight < 0
                or b.budget < 0
                or (b.freight and b.buyer == market.carrier)
                for b in bids
            )
            or lender in buyers | {market.maker}
            or bool(lender) != bool(terms.line_limit)
            or (not lender and terms.fee_bps)
            or (lender == market.carrier and any(b.freight for b in bids))
            or set(inputs) != terms.job.parts.keys()
            or inputs.keys() != terms.restock.keys()
            or len({k.casefold() for k in inputs}) != len(terms.materials)
            or len(set(lots)) != len(lots)
            or any(r.booked > r.stock for r in terms.materials)
            or any(not 0 <= n <= 12 for n in scales.values())
            or terms.shift.booked > terms.shift.minutes
            or terms.shift.code != terms.job.machine
            or terms.job.day != terms.shift.day
        ):
            raise risk_error("CYCLE_INVALID")
        if terms.chain:
            terms.chain.validate_links(terms, market.maker, lender)
            if ESCROW in terms.chain.members():
                raise risk_error("CHAIN_INVALID")
            actors.update(terms.chain.members())
        if terms.stages:
            excluded = buyers | {market.maker, market.carrier, ESCROW}
            if lender:
                excluded.add(lender)
            if terms.chain:
                excluded.update(terms.chain.members())
            terms.stages.validate_parties(excluded, market.scale)
            actors.update(terms.stages.pledges)
        opening = {m: cash.get(m, ZERO) for m in sorted(actors)}
        calendar: list[list[Payment]] = [[] for _ in range(CYCLES)]
        for p in contracts:
            day = (p.deadline - start).days
            if day >= CYCLES * DAYS:
                raise risk_error("CYCLE_INVALID")
            calendar[max(0, day) // DAYS].append(p)
        reference = _Book(opening.copy())
        baseline = [
            reference.close(rows, start + timedelta(days=i * DAYS))
            for i, rows in enumerate(calendar)
        ]
        trial = _Trial(
            start, calendar, opening, market, terms, lender, scales, inputs, reference, baseline
        )
        eligible = []
        failures = []
        counts: Counter[str] = Counter()
        ordered = sorted(bids, key=lambda b: b.buyer)
        for size in range(1, len(bids) + 1):
            for subset in combinations(ordered, size):
                path = trial.attempt(subset)
                if isinstance(path, Failure):
                    counts[path.reason] += 1
                    failures.append(path)
                else:
                    eligible.append(path)
        eligible.sort(key=lambda p: (-p.volume, -p.avoided, -p.margin, p.peak_draw, p.buyers))
        example = max(failures, key=lambda f: (f.period, len(f.buyers)), default=None)
        return Search(
            baseline, eligible, 2 ** len(bids) - 1, dict(counts), example, trial, tuple(ordered)
        )
