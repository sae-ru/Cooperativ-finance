"""Continuation of a prepaid production plan after a single interrupted batch."""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

from pydantic import Field

from cooperative_clearing.modules.clearing.domain.early_warning import ZERO, Payment
from cooperative_clearing.modules.risk.domain.acceptance import Acceptance, settle_incident
from cooperative_clearing.modules.risk.domain.continuity import (
    Breakdown,
    Continuity,
    ContinuityReport,
    PathKey,
    SupplyFailure,
    Window,
    disrupt_again,
    path_key,
    paths,
    refill,
    reroute,
    reserve,
    routes,
    surplus,
)
from cooperative_clearing.modules.risk.domain.cycle import (
    CYCLES,
    DAYS,
    ESCROW,
    Bid,
    CyclePeriod,
    Programme,
    Search,
    _Book,
    _Trial,
)
from cooperative_clearing.modules.risk.domain.demand import payment_late
from cooperative_clearing.modules.risk.domain.interruption import Shock
from cooperative_clearing.modules.risk.domain.production import Amount, Input
from cooperative_clearing.modules.risk.domain.types import risk_error


class Recovery(Input):
    accepted_bps: int = Field(strict=True, ge=0, lt=10000)
    resume: bool = Field(strict=True)
    repair_days: int = Field(strict=True, ge=0, le=365)
    repair_cost: Amount
    immediate_cover: bool = Field(default=False, strict=True)
    continuity: Continuity | None = None


@dataclass(frozen=True, slots=True)
class RestartPeriod:
    number: int
    through: date
    action: str
    reason: str | None
    sales: Decimal
    stock: dict[str, Decimal]
    shortage: dict[str, Decimal]
    old_arrears: Decimal
    refund_due: Decimal
    loan_due: Decimal
    buyer_gap: Decimal
    repair_gap: Decimal
    start_gap: Decimal
    funds: Decimal
    external: Decimal
    wear: Decimal
    repair_spent: Decimal
    draw: Decimal
    reserved: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class RestartReport:
    supplier: str
    material: str | None
    failed_at: date
    ready_at: date
    orders: list[Acceptance]
    contributions: dict[str, Decimal]
    covered_at: date | None
    exposed: Decimal
    covered: Decimal
    refunded: Decimal
    refund_due: Decimal
    loan_due: Decimal
    loan_paid: Decimal
    wear_gap: Decimal
    replacement_cost: Decimal
    repair_spent: Decimal
    restarted: int | None
    stopped_sales: Decimal
    stopped_arrears: Decimal
    sales: Decimal
    lost_sales: Decimal
    external: Decimal
    wear: Decimal
    delayed: int
    periods: list[RestartPeriod]
    closing: dict[str, Decimal]
    continuity: ContinuityReport | None = None


def _fork(book: _Book) -> _Book:
    return _Book(book.cash.copy(), book.unpaid.copy(), {k: v.copy() for k, v in book.flows.items()})


def _idle(trial: _Trial, book: _Book, i: int) -> _Book:
    result = _fork(book)
    for j in range(i, CYCLES):
        result.close(trial.calendar[j], trial.start + timedelta(days=j * DAYS))
    return result


def _delayed(reference: _Book, book: _Book) -> int:
    return sum(
        payment_late(flow, book.flows.get(key, []))
        for key, flow in reference.flows.items()
        if not key.startswith("cycle/")
    )


def _debts(book: _Book) -> tuple[Decimal, Decimal, Decimal]:
    old = refund = loan = ZERO
    for p in book.unpaid:
        if p.key == "cycle/loan":
            loan += p.amount
        elif p.key.startswith("cycle/refund/"):
            refund += p.amount
        else:
            old += p.amount
    return old, refund, loan


@dataclass(frozen=True, slots=True)
class _Action:
    book: _Book
    name: str
    sales: Decimal
    external: Decimal
    wear: Decimal
    repairs: Decimal
    draw: Decimal
    purchase: CyclePeriod | None = None
    event: Breakdown | None = None


def _cost(trial: _Trial, missing: dict[str, Decimal]) -> Decimal:
    return sum((trial.money(q * trial.terms.restock[k].price) for k, q in missing.items()), ZERO)


@dataclass(frozen=True, slots=True)
class _WindowInput:
    book: _Book
    choice: Programme
    bids: tuple[Bid, ...]
    index: int
    missing: dict[str, Decimal]
    ready: date
    policy: Recovery
    started: bool
    repaired: bool
    wear_gap: Decimal
    check_buffer: bool | None = None


def _execute(
    trial: _Trial,
    window: _WindowInput,
    grant: Decimal = ZERO,
    repeat: SupplyFailure | None = None,
    plan: CyclePeriod | None = None,
) -> _Action | str:
    policy, choice, book, bids, i = (
        window.policy,
        window.choice,
        window.book,
        window.bids,
        window.index,
    )
    missing, wear_gap = window.missing, window.wear_gap
    if not policy.resume:
        return "disabled"
    _, refund, loan = _debts(book)
    if refund or loan:
        return "claims"
    start = trial.start + timedelta(days=i * DAYS)
    if window.ready > start:
        return "downtime"
    period = plan or choice.periods[i]
    maker = trial.market.maker
    supplier_cost = _cost(trial, missing)
    charge = supplier_cost + (ZERO if window.repaired else policy.repair_cost)
    if charge + wear_gap > book.cash[maker] + grant:
        return "repair_cash"
    candidate = _fork(book)
    candidate.cash[maker] -= charge + wear_gap - grant
    rows = trial.calendar[i].copy()
    releases: list[tuple[str, Decimal, date]] = []
    if missing:
        purchase = refill(trial, period, missing, start)
        if not purchase:
            return "supply"
        purchase, event = disrupt_again(trial, purchase, repeat, rows, releases)
        retained = ZERO
        if purchase.local:
            retained = purchase.local.retained
            releases.extend(
                (s.member_id, s.income, s.arrival) for s in purchase.local.steps if s.income
            )
        rows.extend(
            Payment(f"cycle/repair/{period.number}/{n}", ESCROW, key, day, v, False, False)
            for n, (key, v, day) in enumerate(releases)
        )
        candidate.cash[ESCROW] = retained
        candidate.close(rows, start)
        action = _Action(
            candidate, "repair", ZERO, charge - retained, wear_gap, charge, ZERO, purchase, event
        )
    else:
        if any(candidate.cash[b.buyer] < b.goods + b.freight for b in bids):
            return "buyer_cash"
        if trial.terms.stages and any(
            candidate.cash[k] < v for k, v in trial.terms.stages.pledges.items()
        ):
            return "pledge"
        need = period.advance + period.own + period.draw
        advance, own, draw, gap, funding = trial.funding(
            need, trial.advance_cap(bids), candidate.cash, need - period.outlay
        )
        fee = trial.money(draw * trial.terms.fee_bps / 10000)
        margin = period.margin + period.fee - fee
        inputs = sum(
            (trial.money(r.purchased * trial.inputs[r.code].price) for r in period.materials), ZERO
        )
        late = period.restock_cost + period.initial_cost - (need - period.outlay)
        if (
            gap
            or draw > choice.peak_draw
            or margin <= 0
            or margin + period.restock_cost < inputs
            or period.goods < advance + late + period.wear + draw + fee
        ):
            return "finance"
        run = replace(
            period,
            advance=advance,
            own=own,
            draw=draw,
            fee=fee,
            repaid=draw,
            funding=funding,
            margin=margin,
        )
        run, event = disrupt_again(trial, run, repeat, rows, releases)
        trial.post(candidate, bids, run, rows, extra=releases)
        final = window.check_buffer if window.check_buffer is not None else i == CYCLES - 1
        if not event and trial.terms.require_buffer and final:
            buyer_gap, start_gap = trial.gaps(bids, run, candidate.cash, choice.peak_draw)
            if buyer_gap:
                return "buyer_buffer"
            if start_gap:
                return "start_buffer"
        expenses = (
            run.local.external if run.local else run.outlay + run.initial_cost + run.restock_cost
        )
        action = _Action(
            candidate,
            "running" if window.started else "restart",
            run.goods,
            charge + expenses,
            run.wear + wear_gap,
            charge,
            draw,
            run,
            event,
        )
    return action


def _propose(
    trial: _Trial,
    window: _WindowInput,
    grant: Decimal = ZERO,
    repeat: SupplyFailure | None = None,
    plan: CyclePeriod | None = None,
) -> _Action | str:
    action = _execute(trial, window, grant, repeat, plan)
    if isinstance(action, str):
        return action
    i = window.index
    # Recheck the proposal against a stop before a possible subsequent failure.
    # A material loss is a realized event and cannot undo a committed purchase.
    if not action.event and _delayed(
        _idle(trial, window.book, i), _idle(trial, action.book, i + 1)
    ):
        return "delay"
    return action


@dataclass(slots=True)
class _RecoveryState:
    report: ContinuityReport
    options: list[_Trial]
    current: _Trial
    outages: dict[str, date]
    blocked: set[PathKey]

    def decide(self, window: _WindowInput) -> _Action | str:
        policy, choice, book, bids, i = (
            window.policy,
            window.choice,
            window.book,
            window.bids,
            window.index,
        )
        config = policy.continuity
        assert config
        start = self.current.start + timedelta(days=i * DAYS)
        stats = self.report
        free = surplus(self.current, book, _idle(self.current, book, i), i)[
            self.current.market.maker
        ]
        rejected: Counter[str] = Counter()
        repeat = next((r for r in config.repeats if r.period == i + 1), None)
        current = paths(self.current)
        candidates = []
        for trial in self.options:
            key = path_key(trial)
            if key in self.blocked:
                rejected["limits"] += 1
                continue
            path = paths(trial)
            if any(self.outages.get(k, date.min) > start for row in path.values() for k in row):
                rejected["outage"] += 1
                continue
            plan = reroute(trial, choice.periods[i], bids)
            if not plan:
                rejected["supply"] += 1
                continue
            need = (
                _cost(trial, window.missing)
                + window.wear_gap
                + (ZERO if window.repaired else policy.repair_cost)
            )
            lender = book.cash[trial.lender] if trial.lender else ZERO
            own = max(ZERO, plan.own + plan.draw - min(lender, choice.peak_draw))
            grant = min(config.limit, stats.remaining, max(ZERO, need - max(ZERO, free - own)))
            attempt = _propose(trial, window, grant=grant, plan=plan)
            if isinstance(attempt, str):
                rejected[attempt] += 1
                continue
            assert attempt.purchase
            changes = [k for k in path if current[k] != path[k]]
            latest = max((r.arrival or start for r in attempt.purchase.materials), default=start)
            rank = (attempt.purchase.restock_cost, latest, grant, len(changes), key)
            candidates.append((rank, trial, plan, attempt, changes, grant))
        result: _Action | str
        selected: dict[str, list[str]] = {}
        charges: dict[str, Decimal] = {}
        changes = []
        grant = ZERO
        if candidates:
            _, trial, plan, action, changes, grant = min(candidates, key=lambda item: item[0])
            self.current = trial
            # The second failure is deliberately excluded from route selection.
            if repeat:
                actual = _propose(trial, window, grant, repeat, plan)
                if isinstance(actual, str):
                    raise risk_error("CYCLE_BALANCE", 409)
                action = actual
            stats.spent += grant
            stats.remaining -= grant
            assert action.purchase
            charges = {r.code: r.cost for r in action.purchase.materials if r.purchased}
            selected = {k: v for k, v in paths(trial).items() if k in charges}
            if action.event:
                event = action.event
                stats.failures.append(event)
                self.outages[event.supplier] = event.day + timedelta(days=config.outage_days)
            result = action
        else:
            result = next(
                (
                    k
                    for k in (
                        "disabled",
                        "claims",
                        "downtime",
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
                    )
                    if k in rejected
                ),
                "supply",
            )
        if repeat and (isinstance(result, str) or not result.event):
            stats.skipped.append(i + 1)
        stats.windows.append(
            Window(
                i + 1,
                selected,
                charges,
                changes,
                grant,
                stats.remaining,
                dict(rejected),
                len(self.options),
            )
        )
        return result


def respond(
    search: Search,
    choice: Programme,
    shock: Shock,
    policy: Recovery,
    blocked: set[PathKey] | None = None,
) -> RestartReport:
    with localcontext(prec=112):
        trial = search.trial
        index = shock.period - 1
        bids = tuple(b for b in search.bids if b.buyer in choice.buyers)
        config = policy.continuity
        if config:
            config.check(trial, search.bids, shock)
            extra = {k: ZERO for k in sorted(config.members()) if k not in trial.opening}
            trial = replace(trial, opening={**trial.opening, **extra})
        book = _Book(trial.opening.copy())
        for i, prior in enumerate(choice.periods[:index]):
            trial.post(book, bids, prior, trial.calendar[i])
        p = choice.periods[index]
        if policy.immediate_cover and not (trial.terms.stages and trial.terms.stages.pledges):
            raise risk_error("STAGES_INVALID")
        event = settle_incident(
            trial, book, bids, p, shock, policy.accepted_bps, policy.immediate_cover
        )
        stopped = _idle(trial, book, index + 1)
        sales = sum((x.goods for x in choice.periods[:index]), ZERO) + event.sales
        stopped_sales = sales
        ready = event.day + timedelta(days=policy.repair_days)
        target = {r.code: r.closing for r in p.materials}
        missing = event.shortage.copy()
        external, wear = event.external, event.wear
        repairs = ZERO
        restarted = None
        periods = []
        wear_gap = p.cumulative_wear - event.wear
        repaired = False
        if trial.terms.stages:
            # A paid contribution is exhausted. Only the unused nominal
            # amount can be locked again; actual cash is checked afresh.
            stages = trial.terms.stages
            left = {
                k: v - event.contributions[k]
                for k, v in stages.pledges.items()
                if v > event.contributions[k]
            }
            remaining = stages.model_copy(update={"pledges": left})
            trial = replace(trial, terms=trial.terms.model_copy(update={"stages": remaining}))
        state = None
        support = None
        if config:
            support = reserve(config, trial, book, stopped, index + 1)
            unavailable = (
                {event.supplier: event.day + timedelta(days=config.outage_days)}
                if shock.material
                else {}
            )
            state = _RecoveryState(
                support, routes(trial, config), trial, unavailable, blocked or set()
            )
            if _delayed(stopped, _idle(trial, book, index + 1)):
                raise risk_error("CYCLE_BALANCE", 409)
        for i in range(index, CYCLES):
            reason = None
            action = _Action(book, "incident", event.sales, ZERO, ZERO, ZERO, p.draw)
            if i > index:
                window = _WindowInput(
                    book,
                    choice,
                    bids,
                    i,
                    missing,
                    ready,
                    policy,
                    restarted is not None,
                    repaired,
                    wear_gap,
                )
                if state:
                    decision = state.decide(window)
                    trial = state.current
                else:
                    decision = _propose(trial, window)
                if isinstance(decision, str):
                    reason = decision
                    book.close(trial.calendar[i], trial.start + timedelta(days=i * DAYS))
                    action = _Action(book, "idle", ZERO, ZERO, ZERO, ZERO, ZERO)
                else:
                    action = decision
                    book = action.book
                    external += action.external
                    wear += action.wear
                    repairs += action.repairs
                    sales += action.sales
                    wear_gap = ZERO
                    repaired = True
                    if action.name == "repair":
                        missing = {}
                    elif action.name == "restart":
                        restarted = i + 1
                    if action.event:
                        order = action.event.order
                        missing = {action.event.material: order.ordered - order.accepted}
            held = support.remaining if support else ZERO
            if support and i == CYCLES - 1:
                support.release(book, trial.market.scale)
                held = ZERO
            funds = sum(book.cash.values(), ZERO)
            stock = {k: q - missing.get(k, ZERO) for k, q in target.items()}
            if (
                funds + held + external + wear != sum(trial.opening.values(), ZERO)
                or min(stock.values()) < 0
            ):
                raise risk_error("CYCLE_BALANCE", 409)
            old, refund, loan = _debts(book)
            # Measure the funding gap after reserving the remaining repair
            # bill, without debiting the real scenario or forecasting receipts.
            available = book.cash.copy()
            maker = trial.market.maker
            pending = _cost(trial, missing) + wear_gap + (ZERO if repaired else policy.repair_cost)
            if config:
                pending -= min(held, pending, config.limit)
            repair_gap = max(ZERO, pending - available[maker])
            available[maker] = max(ZERO, available[maker] - pending)
            last = choice.periods[-1]
            if state:
                last = reroute(trial, last, bids) or last
            gap, start_gap = trial.gaps(bids, last, available, choice.peak_draw)
            periods.append(
                RestartPeriod(
                    i + 1,
                    choice.periods[i].through,
                    action.name,
                    reason,
                    action.sales,
                    stock,
                    missing,
                    old,
                    refund,
                    loan,
                    gap,
                    repair_gap,
                    start_gap,
                    funds,
                    external,
                    wear,
                    action.repairs,
                    action.draw,
                    held,
                )
            )
        if state:
            tomorrow = periods[-1].through + timedelta(days=1)
            unavailable_now = any(
                state.outages.get(k, date.min) > tomorrow
                for row in paths(trial).values()
                for k in row
            )
            state.report.readiness = next(
                (
                    label
                    for label, missing_condition in (
                        ("claims", bool(refund or loan)),
                        ("stock", bool(missing)),
                        ("downtime", ready > tomorrow),
                        ("outage", unavailable_now),
                        ("repair_cash", bool(wear_gap or (not repaired and policy.repair_cost))),
                        ("buyer_cash", bool(gap)),
                        ("finance", bool(start_gap)),
                    )
                    if missing_condition
                ),
                "ready",
            )
        debts = {p.key: p.amount for p in book.unpaid}
        orders = []
        for order in event.orders:
            key = "cycle/refund/" + order.recipient
            paid = sum((amount for _, amount in book.flows.get(key, [])), ZERO)
            due = debts.get(key, ZERO)
            if paid + order.covered + due != order.exposed:
                raise risk_error("CYCLE_BALANCE", 409)
            orders.append(replace(order, refunded=paid, due=due))
        exposed = sum((o.exposed for o in orders), ZERO)
        covered = sum(event.contributions.values(), ZERO)
        refunded = sum((o.refunded for o in orders), ZERO)
        if support:
            for j, failure in enumerate(support.failures):
                paid = sum((v for _, v in book.flows.get(failure.key, [])), ZERO)
                due = debts.get(failure.key, ZERO)
                if paid + due != failure.order.exposed:
                    raise risk_error("CYCLE_BALANCE", 409)
                support.failures[j] = replace(
                    failure, order=replace(failure.order, refunded=paid, due=due)
                )
                refunded += paid
                exposed += failure.order.exposed
        loan_paid = event.loan_paid + sum((v for _, v in book.flows.get("cycle/loan", [])), ZERO)
        if covered + refunded + refund != exposed or loan_paid + loan != p.draw + p.fee:
            raise risk_error("CYCLE_BALANCE", 409)
        return RestartReport(
            event.supplier,
            shock.material,
            event.day,
            ready,
            orders,
            event.contributions,
            (event.day if policy.immediate_cover else p.through) if covered else None,
            exposed,
            covered,
            refunded,
            refund,
            loan,
            loan_paid,
            wear_gap,
            _cost(trial, event.shortage),
            repairs,
            restarted,
            stopped_sales,
            _debts(stopped)[0],
            sales,
            choice.sales - sales,
            external,
            wear,
            _delayed(trial.reference, book),
            periods,
            book.cash,
            support,
        )
