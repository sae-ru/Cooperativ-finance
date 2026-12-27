"""Monthly production on a fixed approved basket, with a finite, member-funded reserve."""

from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

from pydantic import Field

from cooperative_clearing.modules.clearing.domain.early_warning import ZERO, Payment
from cooperative_clearing.modules.risk.domain.chain import Constraint, allocate
from cooperative_clearing.modules.risk.domain.continuity import (
    Breakdown,
    PathKey,
    SupplyFailure,
    SupplyOptions,
    path_key,
    paths,
    reroute,
    routes,
    surplus,
)
from cooperative_clearing.modules.risk.domain.cycle import (
    DAYS,
    Bid,
    CyclePeriod,
    Programme,
    Search,
    _Book,
    _Trial,
)
from cooperative_clearing.modules.risk.domain.interruption import apportion
from cooperative_clearing.modules.risk.domain.production import Amount
from cooperative_clearing.modules.risk.domain.restart import (
    Recovery,
    _Action,
    _cost,
    _debts,
    _delayed,
    _execute,
    _fork,
    _WindowInput,
)
from cooperative_clearing.modules.risk.domain.types import risk_error


def month_start(anchor: date, offset: int) -> date:
    """Clamp the original day independently, even after a short February."""
    years, index = divmod(anchor.month - 1 + offset, 12)
    year, month = anchor.year + years, index + 1
    return date(year, month, min(anchor.day, monthrange(year, month)[1]))


class Crisis(SupplyFailure):
    month: int = Field(strict=True, ge=1, le=24)


class Outlook(SupplyOptions):
    months: int = Field(strict=True, ge=12, le=24)
    target: Amount
    monthly: Amount
    diversify: bool = Field(strict=True)
    premium_bps: int = Field(strict=True, ge=0, le=10000)
    crises: list[Crisis] = Field(default_factory=list, max_length=24)

    def check(self, search: Search) -> None:
        self.check_sources(search.trial, search.bids)
        links = {k: set(steps) for k, steps in paths(search.trial).items()}
        for other in self.alternatives:
            links[other.material].update(s.member_id for s in other.stages)
        step = Decimal(1).scaleb(-search.trial.market.scale)
        if (
            bool(self.target) != bool(self.fund)
            or bool(self.monthly) != bool(self.fund)
            or any(n != n.quantize(step) for n in (self.monthly, self.target))
            or len({c.month for c in self.crises}) != len(self.crises)
            or any(
                c.month > self.months
                or c.material not in links
                or (c.supplier is not None and c.supplier not in links[c.material])
                for c in self.crises
            )
        ):
            raise risk_error("OUTLOOK_INVALID")


@dataclass(slots=True)
class SourceMix:
    # Volume at risk is measured on paid orders, including failed ones.
    ordered: dict[str, Decimal] = field(default_factory=dict)
    links: dict[str, Decimal] = field(default_factory=dict)
    peak_bps: int = 0

    def concentration(self, path: list[str], quantity: Decimal) -> tuple[Decimal, Decimal]:
        total = sum(self.ordered.values(), ZERO) + quantity
        worst = max(
            max(self.links.values(), default=ZERO),
            max(self.links.get(k, ZERO) + quantity for k in path),
        )
        old = self.ordered.get(path[0], ZERO)
        squared = sum((n * n for n in self.ordered.values()), ZERO)
        return worst / total, (squared - old * old + (old + quantity) ** 2) / (total * total)

    def record(self, path: list[str], quantity: Decimal) -> None:
        self.ordered[path[0]] = self.ordered.get(path[0], ZERO) + quantity
        for k in path:
            self.links[k] = self.links.get(k, ZERO) + quantity
        self.peak_bps = int(max(self.links.values()) * 10000 / sum(self.ordered.values(), ZERO))


@dataclass(frozen=True, slots=True)
class Month:
    month: int
    start: date
    through: date
    action: str
    reason: str | None
    sales: Decimal
    paths: dict[str, list[str]]
    purchased: dict[str, Decimal]
    cost: Decimal
    premium: Decimal
    stock: dict[str, Decimal]
    shortage: dict[str, Decimal]
    deposit: Decimal
    grant: Decimal
    reserve: Decimal
    funds: Decimal
    external: Decimal
    wear: Decimal
    old_arrears: Decimal
    refund_due: Decimal
    rejected: dict[str, int]
    failed_link: str | None = None


@dataclass(frozen=True, slots=True)
class Forecast:
    through: date
    periods: list[Month]
    running: int
    longest_pause: int
    ready: bool
    readiness: str
    sales: Decimal
    lost_sales: Decimal
    external: Decimal
    wear: Decimal
    deposits: dict[str, Decimal]
    contributions: dict[str, Decimal]
    deposited: Decimal
    spent: Decimal
    returned: Decimal
    refills: int
    sources: dict[str, SourceMix]
    failures: list[Breakdown]
    skipped: list[int]
    exposed: Decimal
    refunded: Decimal
    refund_due: Decimal
    delayed: int
    closing: dict[str, Decimal]
    budgets: dict[str, Decimal]


class _Fund:
    """Cumulative consent caps and a separate balance for each contributor."""

    def __init__(self, config: Outlook, scale: int) -> None:
        self.config = config
        self.scale = scale
        self.deposits = dict.fromkeys(sorted(config.fund), ZERO)
        self.left = self.deposits.copy()
        self.refills = 0
        self.depleted = False

    @property
    def reserve(self) -> Decimal:
        return sum(self.left.values(), ZERO)

    def collect(self, book: _Book, free: dict[str, Decimal]) -> Decimal:
        caps = {k: min(free[k], self.config.fund[k] - v) for k, v in self.deposits.items()}
        amount = min(
            sum(caps.values(), ZERO), self.config.monthly, self.config.target - self.reserve
        )
        for k, v in apportion(amount, caps, self.scale).items():
            book.cash[k] -= v
            self.left[k] += v
            self.deposits[k] += v
        if self.depleted and self.reserve == self.config.target:
            self.refills += 1
            self.depleted = False
        return amount

    def pay(self, grant: Decimal) -> None:
        for k, v in apportion(grant, self.left, self.scale).items():
            self.left[k] -= v
        if grant:
            self.depleted = True


def _project(book: _Book, rows: list[Payment], start: date, end: date) -> _Book:
    if start > end or not (book.unpaid or rows):
        return book
    projected = _fork(book)
    projected.close(rows, start, end)
    return projected


def _plan(
    trial: _Trial, choice: Programme, bids: tuple[Bid, ...], month: int, initial: bool
) -> CyclePeriod | None:
    p = choice.periods[0 if initial else 1]
    shift = trial.start + timedelta(days=DAYS - 1) - p.through
    base = replace(
        p,
        number=month,
        production=p.production + shift,
        sale=p.sale + shift,
        through=p.through + shift,
    )
    if not initial:
        return reroute(trial, base, bids)
    # Keep any one-off stock build on its approved route, even after a delayed start.
    materials = [
        replace(
            r,
            ordered=r.ordered + shift if r.ordered else None,
            arrival=r.arrival + shift if r.arrival else None,
        )
        for r in p.materials
    ]
    local = allocate(
        trial.terms,
        trial.market.maker,
        trial.start,
        sum((b.quantity for b in bids), ZERO),
        trial.market.scale,
        materials,
        p.outlay + p.initial_cost + p.restock_cost,
    )
    if isinstance(local, Constraint):
        return None
    return replace(base, materials=materials, local=local)


@dataclass(frozen=True, slots=True)
class _Option:
    trial: _Trial
    plan: CyclePeriod
    action: _Action
    grant: Decimal
    cost: Decimal
    peak: Decimal
    squared: Decimal
    changed: int


def _select(options: list[_Option], cfg: Outlook) -> tuple[_Option, Decimal]:
    minimum = min(o.cost for o in options)
    eligible = [o for o in options if o.cost * 10000 <= minimum * (10000 + cfg.premium_bps)]
    choice = min(
        eligible,
        key=lambda o: (
            o.peak if cfg.diversify else ZERO,
            o.squared if cfg.diversify else ZERO,
            o.cost,
            o.grant,
            o.changed,
            path_key(o.trial),
        ),
    )
    return choice, choice.cost - minimum


@dataclass(slots=True)
class _Line:
    original: _Trial
    current: _Trial
    options: list[_Trial]
    blocked: set[PathKey]
    fund: _Fund
    unavailable: dict[str, date] = field(default_factory=dict)
    mix: dict[str, SourceMix] = field(default_factory=dict)

    def choose(
        self,
        window: _WindowInput,
        month: int,
        free: Decimal,
        reference: _Book,
        future: list[Payment],
        end: date,
        denied: Counter[str],
    ) -> tuple[_Option, Decimal] | None:
        cfg = self.fund.config
        choice = window.choice
        initial = not window.started
        offers = []
        current = paths(self.current)
        for candidate in self.options:
            if initial and path_key(candidate) != path_key(self.original):
                continue
            if path_key(candidate) in self.blocked:
                denied["limits"] += 1
                continue
            route = paths(candidate)
            if any(
                self.unavailable.get(k, date.min) > self.current.start
                for row in route.values()
                for k in row
            ):
                denied["outage"] += 1
                continue
            local = replace(candidate, start=self.current.start, calendar=self.current.calendar)
            plan = _plan(local, choice, window.bids, month, initial)
            if not plan:
                denied["supply"] += 1
                continue
            lender = window.book.cash[local.lender] if local.lender else ZERO
            own = max(ZERO, plan.own + plan.draw - min(lender, choice.peak_draw))
            cost = _cost(local, window.missing)
            grant = min(cfg.limit, self.fund.reserve, max(ZERO, cost - max(ZERO, free - own)))
            attempt = _execute(local, window, grant, plan=plan)
            if isinstance(attempt, str):
                denied[attempt] += 1
                continue
            after = _project(attempt.book, future, plan.through + timedelta(days=1), end)
            if _delayed(reference, after):
                denied["delay"] += 1
                continue
            purchase = attempt.purchase
            assert purchase
            ratios = [
                self.mix.get(r.code, SourceMix()).concentration(
                    route[r.code], r.purchased + r.initial_purchase
                )
                for r in purchase.materials
                if r.code in route and r.purchased + r.initial_purchase
            ]
            offers.append(
                _Option(
                    local,
                    plan,
                    attempt,
                    grant,
                    purchase.restock_cost + (plan.initial_cost if initial else ZERO),
                    max((q[0] for q in ratios), default=ZERO),
                    sum((q[1] for q in ratios), ZERO),
                    sum(current[k] != v for k, v in route.items()),
                )
            )
        return _select(offers, cfg) if offers else None


def _reason(denied: Counter[str]) -> str:
    for key in (
        "budget",
        "claims",
        "delay",
        "repair_cash",
        "finance",
        "buyer_cash",
        "pledge",
        "buyer_buffer",
        "start_buffer",
        "supply",
        "limits",
        "outage",
    ):
        if denied[key]:
            return key
    return "supply"


def _readiness(
    line: _Line, window: _WindowInput, month: int, end: date, budget: dict[str, Decimal]
) -> str:
    """Test the next batch on a copy. A costly emergency route can be unprofitable."""
    if _debts(window.book)[1]:
        return "claims"
    if window.missing:
        return "stock"
    if any(budget[b.buyer] < b.goods + b.freight for b in window.bids):
        return "budget"
    start = end + timedelta(days=1)
    through = end + timedelta(days=DAYS)
    trial = replace(line.current, start=start, calendar=[[]])
    probe = replace(line, current=trial)
    stop = _project(window.book, [], start, through)
    denied: Counter[str] = Counter()
    option = probe.choose(window, month + 1, ZERO, stop, [], through, denied)
    return "ready" if option else _reason(denied)


def forecast(
    search: Search,
    choice: Programme,
    config: Outlook,
    contracts: list[Payment],
    blocked: set[PathKey] | None = None,
) -> Forecast:
    """Independent monthly run starting at day one, never from the 84-day closing balance."""
    with localcontext(prec=112):
        config.check(search)
        return _forecast(search, choice, config, contracts, blocked or set())


def _forecast(
    search: Search, choice: Programme, cfg: Outlook, contracts: list[Payment], blocked: set[PathKey]
) -> Forecast:
    base = search.trial
    bids = tuple(b for b in search.bids if b.buyer in choice.buyers)
    budget = {b.buyer: b.budget for b in bids}
    end = month_start(base.start, cfg.months) - timedelta(days=1)
    if any(p.deadline > end or p.key.startswith("cycle/") for p in contracts):
        raise risk_error("OUTLOOK_INVALID")
    people = cfg.members() | {p.payer for p in contracts} | {p.recipient for p in contracts}
    book = _Book({**dict.fromkeys(sorted(people), ZERO), **base.opening})
    initial = sum(book.cash.values(), ZERO)
    reference = _project(book, contracts, base.start, end)
    fund = _Fund(cfg, base.market.scale)
    line = _Line(base, base, routes(base, cfg), blocked, fund)
    inventory = {k: r.stock - r.booked for k, r in base.inputs.items()}
    target = {r.code: r.closing for r in choice.periods[0].materials}
    missing: dict[str, Decimal] = {}
    crises = {c.month: c for c in cfg.crises}
    periods = []
    failures = []
    skipped = []
    external = wear = sales = spent = ZERO
    running = pause = longest = 0
    remaining = list(contracts)
    policy = Recovery(accepted_bps=0, resume=True, repair_days=0, repair_cost=ZERO)
    for month in range(1, cfg.months + 1):
        start = month_start(base.start, month - 1)
        through = month_start(base.start, month) - timedelta(days=1)
        cutoff = start + timedelta(days=DAYS)
        rows = [p for p in remaining if p.deadline < cutoff]
        future = [p for p in remaining if p.deadline >= cutoff]
        line.current = replace(line.current, start=start, calendar=[rows, future])
        stop = _project(book, remaining, start, end)
        free = surplus(line.current, book, stop, 0)
        deposit = fund.collect(book, free)
        if deposit and _delayed(stop, _project(book, remaining, start, end)):
            raise risk_error("CYCLE_BALANCE", 409)
        window = _WindowInput(
            book,
            choice,
            bids,
            0,
            missing,
            start,
            policy,
            bool(running),
            True,
            ZERO,
            month == cfg.months,
        )
        denied: Counter[str] = Counter()
        if not missing and any(budget[b.buyer] < b.goods + b.freight for b in bids):
            denied["budget"] += 1
            selection = None
        else:
            selection = line.choose(
                window, month, free[base.market.maker], stop, future, end, denied
            )
        event = crises.get(month)
        failed_link = None
        grant = cost = premium = earned = ZERO
        reason = None
        bought = {}
        selected = {}
        if selection:
            chosen, premium = selection
            line.current = chosen.trial
            action = chosen.action
            # Only the chosen, paid procurement can suffer this month's failure.
            if event and (
                not event.supplier or event.supplier in paths(line.current)[event.material]
            ):
                # A shared processor can halt multiple routes, but the direct
                # seller remains responsible for the buyer's paid order.
                failure = event.model_copy(update={"supplier": None})
                actual = _execute(line.current, window, chosen.grant, failure, chosen.plan)
                if isinstance(actual, str):
                    raise risk_error("CYCLE_BALANCE", 409)
                action = actual
            purchase = action.purchase
            assert purchase
            grant, cost = chosen.grant, chosen.cost
            fund.pay(grant)
            spent += grant
            book = action.book
            external += action.external
            wear += action.wear
            earned = action.sales
            sales += earned
            if earned:
                for b in bids:
                    budget[b.buyer] -= b.goods + b.freight
                label = "restart" if missing or (running and pause) else "running"
                running += 1
            else:
                label = "repair"
            missing = {}
            if action.event:
                loss = action.event
                failures.append(loss)
                failed_link = event.supplier if event and event.supplier else loss.supplier
                line.unavailable[failed_link] = loss.day + timedelta(days=cfg.outage_days)
                missing = {loss.material: loss.order.ordered - loss.order.accepted}
            route = paths(line.current)
            for r in purchase.materials:
                q = r.purchased + (r.initial_purchase if running == 1 and earned else ZERO)
                if q:
                    bought[r.code] = q
                    if r.code in route:
                        selected[r.code] = route[r.code]
                        line.mix.setdefault(r.code, SourceMix()).record(route[r.code], q)
            inventory = {k: q - missing.get(k, ZERO) for k, q in target.items()}
        else:
            reason = _reason(denied)
            label = "idle"
            book.close(rows, start)
        if event and (not failures or failures[-1].period != month):
            skipped.append(month)
        if cutoff <= through:
            book.close([p for p in future if p.deadline <= through], cutoff, through)
        remaining = [p for p in future if p.deadline > through]
        pause = 0 if earned else pause + 1
        longest = max(longest, pause)
        old, due, loan = _debts(book)
        funds = sum(book.cash.values(), ZERO)
        if (
            funds + fund.reserve + wear + external != initial
            or min(inventory.values()) < 0
            or loan
            or min(book.cash.values()) < 0
        ):
            raise risk_error("CYCLE_BALANCE", 409)
        periods.append(
            Month(
                month,
                start,
                through,
                label,
                reason,
                earned,
                selected,
                bought,
                cost,
                premium,
                inventory,
                missing,
                deposit,
                grant,
                fund.reserve,
                funds,
                external,
                wear,
                old,
                due,
                dict(denied),
                failed_link,
            )
        )
    resolved = []
    exposed = refunded = ZERO
    for loss in failures:
        paid = sum((v for _, v in book.flows.get(loss.key, [])), ZERO)
        open_claim = next((p.amount for p in book.unpaid if p.key == loss.key), ZERO)
        if loss.order.exposed != paid + open_claim:
            raise risk_error("CYCLE_BALANCE", 409)
        exposed += loss.order.exposed
        refunded += paid
        resolved.append(replace(loss, order=replace(loss.order, refunded=paid, due=open_claim)))
    parts = {k: v - fund.left[k] for k, v in fund.deposits.items()}
    for k, cash in fund.left.items():
        book.cash[k] += cash
    if (
        sum(book.cash.values(), ZERO) + wear + external != initial
        or sum(parts.values(), ZERO) != spent
        or exposed != refunded + due
    ):
        raise risk_error("CYCLE_BALANCE", 409)
    probe = _WindowInput(
        book, choice, bids, 0, missing, end, policy, bool(running), True, ZERO, False
    )
    readiness = _readiness(line, probe, cfg.months, end, budget)
    return Forecast(
        end,
        periods,
        running,
        longest,
        readiness == "ready",
        readiness,
        sales,
        choice.periods[0].goods * cfg.months - sales,
        external,
        wear,
        fund.deposits,
        parts,
        sum(fund.deposits.values(), ZERO),
        spent,
        fund.reserve,
        fund.refills,
        line.mix,
        resolved,
        skipped,
        exposed,
        refunded,
        due,
        _delayed(reference, book),
        book.cash,
        budget,
    )
