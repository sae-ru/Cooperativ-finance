"""Coupled monthly cash, production, household demand and mutual insurance shocks."""

from dataclasses import dataclass, replace
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from cooperative_clearing.modules.clearing.stress.forecast import planned_trial
from cooperative_clearing.modules.clearing.stress.insurance import (
    LINES,
    InsuranceState,
    Shock,
    _tape,
)
from cooperative_clearing.modules.clearing.stress.premiums import (
    INVOICE,
    PremiumExperiment,
    _assess,
    _recent,
    pay_ring,
)
from cooperative_clearing.modules.clearing.stress.redistribution import (
    RoutingAudit,
    RoutingControls,
    RoutingMonth,
    RoutingState,
)
from cooperative_clearing.modules.risk.domain.adaptive_sharing import BenefitPolicy
from cooperative_clearing.modules.risk.domain.cash_forecast import reserve_units
from cooperative_clearing.modules.risk.domain.coordination import (
    Controls,
    Market,
    Offer,
    Sale,
    pace,
    replenish,
    storage_limit,
)
from cooperative_clearing.modules.risk.domain.deferred_demand import (
    DemandAudit,
    DemandBook,
    DemandMonth,
    DemandPolicy,
)
from cooperative_clearing.modules.risk.domain.demand_forecast import ForecastAudit, ForecastMonth
from cooperative_clearing.modules.risk.domain.gain_sharing import SharingRules
from cooperative_clearing.modules.risk.domain.order_priority import OrderLedger
from cooperative_clearing.modules.risk.domain.premiums import funding_need
from cooperative_clearing.modules.risk.domain.redistribution import Terms
from cooperative_clearing.modules.risk.domain.reserve import ZERO

BATCHES = 3
TARGET = LINES * BATCHES
PRICE, INPUT, WAGE = 10, 4, 2
COST = INPUT + WAGE
Objection = Literal[
    "PERSONAL",
    "BUYERS",
    "PRODUCERS",
    "INSURANCE",
    "OUTPUT",
    "WAIT",
    "LOST",
    "COST",
    "URGENT",
    "DISPLACED",
    "ENTRY",
    "BASELINE",
    "VALUE",
]
Strategy = Literal[
    "FIXED_CONTROL",
    "FIXED",
    "ADAPTIVE_CONTROL",
    "ADAPTIVE",
    "COORDINATED_CONTROL",
    "COORDINATED",
    "LOCAL_CONTROL",
    "LOCAL",
    "OPEN_CONTROL",
    "OPEN",
    "SAFE_CONTROL",
    "SAFE",
    "SHARED_CONTROL",
    "SHARED",
    "BALANCED_CONTROL",
    "BALANCED",
    "RECOVERY_CONTROL",
    "RECOVERY",
    "PRIORITY_CONTROL",
    "PRIORITY",
    "GUARDED_CONTROL",
    "GUARDED",
    "FORECAST_CONTROL",
    "FORECAST",
    "RESERVED_CONTROL",
    "RESERVED",
]


class JointExperiment(PremiumExperiment):
    demand: DemandPolicy | None = Field(None, exclude_if=lambda v: v is None)
    routing: RoutingControls | None = Field(None, exclude_if=lambda v: v is None)
    coordination: Controls | None = Field(None, exclude_if=lambda v: v is None)
    cash: int = Field(60, strict=True, ge=0, le=1_000_000)
    surge: int = Field(40, strict=True, ge=0, le=1_000_000)
    wallet: int = Field(6, strict=True, ge=0, le=1_000_000)
    raw_cut_bps: int = Field(7000, strict=True, ge=0, le=10_000)
    demand_cut_bps: int = Field(5000, strict=True, ge=0, le=10_000)

    def arrivals(self, month: int) -> int:
        if self.demand and self.demand.quiet_every and month % self.demand.quiet_every == 0:
            return 1
        return BATCHES

    def orders(self, month: int) -> list[int]:
        priority = self.demand.priority if self.demand else None
        size = self.arrivals(month)
        return [size if not priority or month >= priority.start(i) else 0 for i in range(LINES)]

    @model_validator(mode="after")
    def opening_inventory(self) -> Self:
        if self.demand:
            if self.demand.buyer_waits and len(self.demand.buyer_waits) != LINES:
                raise ValueError("one deadline per buyer required")
            routing = self.routing or RoutingControls()
            sharing = routing.sharing or SharingRules()
            if not sharing.adaptive:
                sharing = sharing.model_copy(update={"adaptive": BenefitPolicy()})
            self.routing = routing.model_copy(update={"sharing": sharing})
        if self.routing:
            if self.coordination is None:
                self.coordination = Controls()
            if (
                self.routing.initial * INPUT > self.cash
                or self.routing.initial * LINES > self.coordination.storage
            ):
                raise ValueError("Opening inventory exceeds budget or storage")
        return self


@dataclass(frozen=True)
class Decision:
    storage_limit: int
    bought: int
    used: int
    owned: int
    discount: int
    urgent: int
    deferred: int


@dataclass(frozen=True)
class JointMonth:
    month: int
    loss: int
    personal: int
    premium: int
    withheld: int
    reserve: int
    protected: int
    rebuilt: int
    indemnity: int
    uncovered: int
    outstanding: int
    unpaid: int
    balance: int
    required: int
    cash: int
    wallet: int
    income: int
    stock: int
    delivered: int
    produced: int
    raw_gap: int
    buy_gap: int
    finance_gap: int
    material_gap: int
    missed: int
    extra: int
    defaults: int
    arrears: int
    joint: bool
    routing: Annotated[RoutingMonth | None, Field(exclude_if=lambda v: v is None)] = None
    coordination: Annotated[Decision | None, Field(exclude_if=lambda v: v is None)] = None
    demand: Annotated[DemandMonth | None, Field(exclude_if=lambda v: v is None)] = None
    forecast: Annotated[ForecastMonth | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class JointTrial:
    mode: Strategy
    joint_months: int
    first_joint: int | None
    longest_joint: int
    premium: int
    withheld: int
    rebuilt: int
    loss: int
    personal: int
    indemnity: int
    uncovered: int
    produced: int
    buy_gap: int
    finance_gap: int
    material_gap: int
    missed: int
    extra: int
    defaults: int
    arrears: int
    timeline: list[JointMonth]
    audit: Annotated[RoutingAudit | None, Field(exclude_if=lambda v: v is None)] = None
    objections: Annotated[list[Objection] | None, Field(exclude_if=lambda v: v is None)] = None
    demand: Annotated[DemandAudit | None, Field(exclude_if=lambda v: v is None)] = None
    forecast: Annotated[ForecastAudit | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class JointReport:
    experiment: JointExperiment
    cases: int
    trials: list[JointTrial]
    recommended: Annotated[
        Literal[
            "SAFE",
            "LOCAL",
            "SHARED",
            "BALANCED",
            "RECOVERY",
            "PRIORITY",
            "GUARDED",
            "FORECAST",
            "RESERVED",
        ]
        | None,
        Field(exclude_if=lambda v: v is None),
    ] = None


@dataclass(frozen=True)
class Output:
    income: int
    delivered: int
    remaining: int
    produced: int
    buy_gap: int
    finance_gap: int
    material_gap: int
    used: int
    discount: int
    sales: list[Sale]


def _produce(
    spec: JointExperiment,
    index: int,
    disruption: bool,
    stock: int,
    cash: list[int],
    wallets: list[int],
    due: list[int],
    market: Market,
    owned: list[int],
    hold: int,
    routing: RoutingState | None = None,
) -> Output:
    """Only batches with a paying buyer and prefinanced inputs enter the raw material queue."""
    delivery = TARGET * (10_000 - (spec.raw_cut_bps if disruption else 0)) // 10_000
    delivered = min(TARGET - stock, delivery)
    stock += delivered
    income = 2 * spec.income * (10_000 - (spec.demand_cut_bps if disruption else 0)) // 10_000
    arrivals = spec.orders(index + 1)
    policy = spec.demand.priority if spec.demand and routing and routing.prioritize else None
    tiers = [policy.tiers(i, index + 1, a) for i, a in enumerate(arrivals)] if policy else None
    offers = [
        Offer(
            arrivals[i],
            wallets[i] + income,
            max(0, cash[i] - due[i]),
            owned[i],
        )
        for i in range(LINES)
    ]
    sales = market.sell(offers, stock, index, hold=hold, priority=tiers)
    if routing and routing.local:
        routing.postponed = 0
        # First see whether expansion would actually consume a protected wallet.
        # Capping hypothetical demand prematurely can reorder the raw-material
        # queue even with no substitutions. Both passes precede any cash posting.
        caps = [routing.budget(i, o.wallet) for i, o in enumerate(offers)]
        if any(s.revenue > caps[i] for i, s in enumerate(sales)):
            guarded = [replace(o, wallet=caps[i]) for i, o in enumerate(offers)]
            before = sum(s.sold for s in sales)
            sales = market.sell(guarded, stock, index, hold=hold, priority=tiers)
            routing.postponed = max(0, before - sum(s.sold for s in sales))
    for i, s in enumerate(sales):
        cash[i] += s.revenue - s.cost
        owned[i] -= s.used
        wallets[i] += income - s.revenue
        # Wages accrue to other households after the order cutoff.
        wallets[(i + 1) % LINES] += WAGE * s.sold
    produced = sum(s.sold for s in sales)
    used = sum(s.used for s in sales)
    return Output(
        income * LINES,
        delivered,
        stock - produced + used,
        produced,
        sum(s.buy_gap for s in sales),
        sum(s.finance_gap for s in sales),
        sum(s.material_gap for s in sales),
        used,
        sum(s.discount for s in sales),
        sales,
    )


def _prepare(
    spec: JointExperiment,
    recent_groups: set[int],
    wallets: list[int],
    cash: list[int],
    due: list[int],
    income: int,
    market: Market,
    owned: list[int],
    hold: int,
    late: list[int],
    stock: int,
    index: int,
    available: list[int] | None = None,
) -> tuple[list[int], int]:
    """Stress next opening, using only orders and funding known at today's cutoff."""
    reserves = []
    ready = []
    next_arrivals = spec.orders(index + 2)
    bps = spec.rules.reserve_bps if spec.rules.reserve_bps is not None else 2500
    for i in range(LINES):
        # A missed delivery anywhere in the group raises the next possible order.
        extra = spec.surge if i // 4 in recent_groups else reserve_units(spec.surge, bps)
        incoming = min(cash[i - 1], due[i - 1])
        next_due = INVOICE + extra - incoming
        # No advances from the fund, customers or unpaid invoices.
        # A prepayment is illiquid. Leave cash for the full surprise invoice
        # even where the regular contribution forecast uses a partial buffer.
        surplus = max(0, cash[i] - due[i] - max(spec.buffer, INVOICE + spec.surge - incoming))
        offer = Offer(
            BATCHES if next_arrivals[i] else 0, wallets[i] + income // LINES, surplus, owned[i]
        )
        demand = market.affordable(offer)
        working = demand * COST - min(owned[i], demand) * INPUT
        reserves.append(max(spec.buffer, next_due + working))
        # Only convert an already protected raw-material budget to stock.
        # The purchase must not reduce the excess available to the fund.
        room = (reserves[i] - spec.buffer) // INPUT
        ready.append(0 if late[i] else min(market.ready(offer), owned[i] + room))
    if available is not None:
        available.extend(max(0, n - ready[i]) for i, n in enumerate(owned))
    if not hold:
        return reserves, 0
    # Stress the next delivery without observing the next shock.
    supply = TARGET * (10000 - spec.raw_cut_bps) // 10000
    purchases = replenish(ready, owned, supply=supply, stock=stock, storage=hold, start=index)
    for i, amount in enumerate(purchases):
        owned[i] += amount
        cash[i] -= amount * INPUT
        reserves[i] = max(spec.buffer, reserves[i] - amount * INPUT)
    return reserves, sum(purchases)


def _run(
    spec: JointExperiment,
    tape: list[list[Shock]],
    mode: Strategy,
    control: list[list[int]],
    routing: RoutingState | None = None,
    book: DemandBook | None = None,
) -> JointTrial:
    adaptive = mode not in ("FIXED", "FIXED_CONTROL")
    reference = mode.endswith("_CONTROL")
    controls = spec.coordination if routing or mode.startswith("COORDINATED") else None
    market = Market(PRICE, INPUT, WAGE, controls.discount_bps if controls else 0)
    initial = routing.rules.initial if routing else 0
    owned = [initial] * LINES
    state = InsuranceState(spec)
    cash = [spec.cash - initial * INPUT] * LINES
    wallets = [spec.wallet] * LINES
    late = [0] * LINES
    stock = streak = longest = 0
    history: list[JointMonth] = []
    for index, shocks in enumerate(tape):
        month = index + 1
        arrivals = spec.orders(month)
        opening = sum(cash) + sum(wallets) + (routing.balance if routing else 0)
        previous = {s.line for s in tape[index - 1]} if index else set()
        invoices = [INVOICE + (spec.surge if i in previous else 0) for i in range(LINES)]
        due = [invoices[i] + late[i] for i in range(LINES)]
        inventory = stock + sum(owned)
        available: list[int] = []
        if routing:
            routing.pay_previous(cash, due)
        # The observable backlog precedes today's decisions. Both controls use
        # the same authorized monthly ceiling, without promising future premiums.
        outstanding = history[-1].outstanding if history else 0
        urgent_gap = max(0, int(spec.rules.floor) + outstanding - state.balance)
        hold = storage_limit(controls.storage, spec.premium, urgent_gap) if controls else 0
        if routing and routing.rules.storage_cost >= PRICE - COST:
            hold = 0
        output = _produce(
            spec, index, len(previous) >= 2, stock, cash, wallets, due, market, owned, hold, routing
        )
        raw_gap = max(0, TARGET - inventory - output.delivered)
        stock = output.remaining
        groups = {s.line // 4 for batch in tape[max(0, index - 2) : index] for s in batch}
        buffers, bought = (
            _prepare(
                spec,
                groups,
                wallets,
                cash,
                due,
                output.income,
                market,
                owned,
                hold,
                late,
                stock,
                index,
                available if routing else None,
            )
            if adaptive
            else ([spec.buffer] * LINES, 0)
        )
        stock -= bought
        if min(owned) < 0 or inventory + output.delivered != stock + sum(owned) + output.produced:
            raise AssertionError("invented or duplicated material")
        protected = sum(min(buffers[i], max(0, cash[i] - due[i])) for i in range(LINES))
        rebuilt = 0
        for i in range(LINES):
            if not late[i]:
                deposit = state.restore(i, max(0, cash[i] - due[i] - buffers[i]))
                cash[i] -= deposit
                rebuilt += deposit

        recent = _recent(tape, index)
        plan = _assess(
            state, spec, "NONE" if reference else "PROTECTED", cash, late, recent, invoices, buffers
        )
        decision = None
        if controls:
            urgent, deferred = pace(
                int(plan.proposed),
                int(plan.shortfall - plan.shock),
                output.produced,
                max(1, sum(arrivals)),
                controls.pace_bps,
            )
            if deferred:
                limited = spec.model_copy(update={"premium": int(plan.proposed) - deferred})
                plan = _assess(state, limited, "PROTECTED", cash, late, recent, invoices, buffers)
            decision = Decision(
                hold, bought, output.used, sum(owned), output.discount, urgent, deferred
            )
        withheld = 0
        if adaptive and not reference:
            static = _assess(state, spec, "PROTECTED", cash, late, recent, invoices)
            withheld = int(static.proposed - plan.proposed)
        room = [
            max(0, cash[i] - due[i] - buffers[i] - int(p.amount))
            for i, p in enumerate(plan.members)
        ]
        trade = pay_ring(month, cash, late, invoices, plan, control, reference=reference)
        routing_month = None
        demand_month = None
        if routing and decision:
            opening_reserve = routing.balance
            routing_month, material, finance = routing.settle(
                sales=output.sales,
                room=room,
                stock=stock,
                available=available,
                next_income=output.income // LINES,
                owned=owned,
                cash=cash,
                wallets=wallets,
                late=late,
                capacity=BATCHES,
                arrivals=arrivals,
                future=spec.orders(month + 1),
                supply_floor=TARGET * (10000 - spec.raw_cut_bps) // 10000,
                buffers=buffers,
                premium=[int(p.amount) for p in plan.members],
                premium_room=0 if reference else max(0, spec.premium - trade.premium),
                cap_bps=plan.cap_bps,
                book=book,
                fund_gap=max(
                    0, int(min(spec.rules.target, plan.required)) - state.balance - trade.premium
                ),
            )
            if routing_month.dynamic:
                # A share of newly collected margin, already debited from the
                # maker. Book it once in insurance before revealing the shock.
                trade = replace(trade, premium=trade.premium + routing_month.dynamic.insurance)
            extra = 0
            if book:
                demand_month = book.close(arrivals, routing.deliveries, opening_reserve)
                extra = demand_month.additional
            stock -= routing_month.spot
            output = replace(
                output,
                produced=output.produced + material + finance + extra,
                material_gap=output.material_gap - material,
                finance_gap=output.finance_gap - finance,
                used=output.used + material + finance + extra - routing_month.spot,
            )
            decision = replace(decision, owned=sum(owned), used=output.used)
            if inventory + output.delivered != stock + sum(owned) + output.produced:
                raise AssertionError("material reused in redistribution")
        if trade.direct or withheld < 0:
            raise AssertionError("spent earmarked cash")
        if (
            min(cash + wallets) < 0
            or stock < 0
            or sum(cash)
            + sum(wallets)
            + (routing.balance if routing else 0)
            + trade.premium
            + rebuilt
            + INPUT * (output.produced - output.used + bought)
            + (routing_month.paid + routing_month.freight if routing_month else 0)
            != opening + output.income
        ):
            raise AssertionError("unfunded output or duplicated cash")

        # Only now are this month's losses revealed.
        row = state.settle(month, shocks, trade.premium, rebuilt)
        need = funding_need(
            spec.rules, 0, ZERO, (str(i // 4) for i in range(LINES)), state.pending, state.spent
        )
        unpaid = row.requested - row.indemnity
        joint = bool(unpaid and output.material_gap and output.buy_gap)
        streak = streak + 1 if joint else 0
        longest = max(longest, streak)
        history.append(
            JointMonth(
                month,
                row.loss,
                row.personal,
                trade.premium,
                withheld,
                sum(buffers),
                protected,
                rebuilt,
                row.indemnity,
                row.cumulative_gap,
                row.outstanding,
                unpaid,
                row.balance,
                int(need.required),
                sum(cash),
                sum(wallets),
                output.income,
                stock,
                output.delivered,
                output.produced,
                raw_gap,
                output.buy_gap,
                output.finance_gap,
                output.material_gap,
                trade.missed,
                trade.extra,
                trade.defaults,
                sum(late),
                joint,
                routing_month,
                decision,
                demand_month,
            )
        )
    return JointTrial(
        mode,
        sum(r.joint for r in history),
        next((r.month for r in history if r.joint), None),
        longest,
        sum(r.premium for r in history),
        sum(r.withheld for r in history),
        sum(r.rebuilt for r in history),
        sum(r.loss for r in history),
        sum(r.personal for r in history),
        sum(r.indemnity for r in history),
        history[-1].uncovered,
        sum(r.produced for r in history),
        sum(r.buy_gap for r in history),
        sum(r.finance_gap for r in history),
        sum(r.material_gap for r in history),
        sum(r.missed for r in history),
        sum(r.extra for r in history),
        sum(r.defaults for r in history),
        sum(late),
        history,
        demand=book.audit(routing.margin, sum(m.freight + m.storage for m in routing.history))
        if book and routing
        else None,
    )


def objections(path: JointTrial, local: JointTrial) -> list[Objection]:
    """The same retrospective vetoes apply to all alternatives, including fixed sharing."""
    if path.mode.startswith("LOCAL"):
        return []
    checks: dict[Objection, bool] = {
        "PERSONAL": bool(path.audit and path.audit.breaches),
        "BUYERS": path.buy_gap > local.buy_gap,
        "PRODUCERS": path.arrears > local.arrears,
        "INSURANCE": path.uncovered > local.uncovered,
        "OUTPUT": path.produced <= local.produced,
    }
    if path.demand and local.demand:
        actual, ref = path.demand.totals, local.demand.totals
        checks["WAIT"] = actual.waiting > ref.waiting
        checks["LOST"] = actual.expired - actual.recovered > ref.expired - ref.recovered
        checks["COST"] = actual.cost > 0 and path.demand.net_margin <= 0
        if audit := path.demand.priority:
            checks["DISPLACED"] = audit.totals.displaced > 0
            checks["URGENT"] = audit.totals.urgent_displaced > 0
            checks["ENTRY"] = audit.totals.first_displaced > 0
            checks["BASELINE"] = audit.totals.local_shortfall > 0
            checks["VALUE"] = audit.difference < 0
    return [key for key, failed in checks.items() if failed]


def replay(spec: JointExperiment, tape: list[list[Shock]]) -> JointReport:
    if spec.routing:
        rules = spec.routing
        terms = Terms(PRICE, INPUT, WAGE, rules.storage_cost, rules.freight, rules.transfer_price)
        paths: list[JointTrial] = []
        baseline: dict[bool, RoutingState] = {}
        pairs: list[tuple[Strategy, Strategy]] = [
            ("LOCAL_CONTROL", "LOCAL"),
            ("OPEN_CONTROL", "OPEN"),
            ("SAFE_CONTROL", "SAFE"),
        ]
        if rules.sharing:
            pairs[-2:] = [("SAFE_CONTROL", "SAFE"), ("SHARED_CONTROL", "SHARED")]
            if rules.sharing.adaptive:
                pairs.append(("BALANCED_CONTROL", "BALANCED"))
                if spec.demand:
                    pairs.append(("RECOVERY_CONTROL", "RECOVERY"))
                    if spec.demand.priority:
                        pairs.extend(
                            [("PRIORITY_CONTROL", "PRIORITY"), ("GUARDED_CONTROL", "GUARDED")]
                        )
        ledgers: dict[str, OrderLedger] = {}
        for pair in pairs:
            control: list[list[int]] = []
            for mode in pair:
                state = RoutingState(rules, terms, mode, baseline.get(mode.endswith("_CONTROL")))
                book = None
                if spec.demand:
                    name = mode.removesuffix("_CONTROL")
                    match = {"GUARDED": "PRIORITY", "RECOVERY": "BALANCED"}.get(name, "LOCAL")
                    match += "_CONTROL" if mode.endswith("_CONTROL") else ""
                    book = DemandBook(
                        spec.demand,
                        LINES,
                        prioritize=state.prioritize,
                        price=PRICE,
                        cost=COST,
                        freight=rules.freight,
                        reference=match,
                        peer=ledgers.get(match),
                        local=ledgers.get("LOCAL_CONTROL" if mode.endswith("_CONTROL") else "LOCAL")
                        if state.recovery
                        else None,
                    )
                    if book.ledger:
                        ledgers[mode] = book.ledger
                trial = _run(spec, tape, mode, control, state, book)
                ref = baseline.setdefault(mode.endswith("_CONTROL"), state)
                paths.append(replace(trial, audit=state.audit(ref)))
        if spec.demand and spec.demand.priority and spec.demand.priority.forecast:
            modes: tuple[Strategy, ...] = (
                "FORECAST_CONTROL",
                "FORECAST",
                "RESERVED_CONTROL",
                "RESERVED",
            )
            for variant in modes:
                is_control = variant.endswith("_CONTROL")
                release = variant.startswith("RESERVED")
                suffix = "_CONTROL" if is_control else ""
                peer = ("FORECAST" if release else "LOCAL") + suffix
                booked = DemandBook(
                    spec.demand,
                    LINES,
                    prioritize=True,
                    price=PRICE,
                    cost=COST,
                    freight=rules.freight,
                    reference=peer,
                    peer=ledgers[peer],
                    local=ledgers["LOCAL" + suffix] if release else None,
                )
                assert booked.ledger
                ledgers[variant] = booked.ledger
                paths.append(
                    planned_trial(
                        spec,
                        variant,
                        paths[0 if is_control else 1],
                        baseline[is_control],
                        booked,
                        BATCHES,
                    )
                )
        # Only the matched closing snapshot is used in a monthly settlement.
        # Choosing a policy over the full history remains retrospective.
        if rules.sharing and rules.sharing.adaptive:
            for index, path in enumerate(paths):
                paths[index] = replace(path, objections=objections(path, paths[index % 2]))
        options = paths[3::2] if rules.sharing else paths[-1:]
        # The historical strategies are diagnostics only when the caller
        # requires a reservation. They do not enforce the line quota.
        if spec.demand and spec.demand.priority and spec.demand.priority.forecast:
            options = [p for p in options if p.forecast is not None]
        eligible = [
            p
            for p in options
            if p.audit
            and not p.objections
            and not p.audit.breaches
            and p.produced > paths[1].produced
        ]
        best = max(
            eligible,
            key=lambda p: (
                p.produced,
                -p.uncovered,
                -p.arrears,
                -p.demand.totals.waiting if p.demand else 0,
                -p.demand.totals.cost if p.demand else ZERO,
                p.mode == "SHARED",
            ),
            default=paths[1],
        )
        assert best.mode in (
            "SAFE",
            "LOCAL",
            "SHARED",
            "BALANCED",
            "RECOVERY",
            "PRIORITY",
            "GUARDED",
            "FORECAST",
            "RESERVED",
        )
        return JointReport(spec, sum(map(len, tape)), paths, best.mode)
    fixed: list[list[int]] = []
    adaptive: list[list[int]] = []
    results = [
        _run(spec, tape, "FIXED_CONTROL", fixed),
        _run(spec, tape, "FIXED", fixed),
        _run(spec, tape, "ADAPTIVE_CONTROL", adaptive),
        _run(spec, tape, "ADAPTIVE", adaptive),
    ]
    if spec.coordination:
        comparison: list[list[int]] = []
        results.extend(
            [
                _run(spec, tape, "COORDINATED_CONTROL", comparison),
                _run(spec, tape, "COORDINATED", comparison),
            ]
        )
    return JointReport(spec, sum(map(len, tape)), results)


def compare_joint(spec: JointExperiment) -> JointReport:
    return replay(spec, _tape(spec))
