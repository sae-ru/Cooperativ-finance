"""Reserve lines on a funded local schedule and run only independent extra work."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from math import ceil
from typing import TYPE_CHECKING

from cooperative_clearing.modules.clearing.stress.redistribution import RoutingState
from cooperative_clearing.modules.risk.domain.backup_economics import Observation
from cooperative_clearing.modules.risk.domain.booking_accounts import EconomicMonth
from cooperative_clearing.modules.risk.domain.booking_accounts import (
    summarize as summarize_accounts,
)
from cooperative_clearing.modules.risk.domain.booking_funding import Calibration
from cooperative_clearing.modules.risk.domain.capacity_stability import CapacityResult, summarize
from cooperative_clearing.modules.risk.domain.deferred_demand import DemandBook
from cooperative_clearing.modules.risk.domain.demand_forecast import (
    CapacityUse,
    ForecastAudit,
    ForecastMonth,
    ForecastOutcome,
    ReservationCost,
    free_stock,
    free_wallet,
    reservation_cost,
    sum_costs,
    total,
)
from cooperative_clearing.modules.risk.domain.order_priority import OrderLedger
from cooperative_clearing.modules.risk.domain.production_incidents import Emergency, aggregate
from cooperative_clearing.modules.risk.domain.redistribution import (
    Job,
    Position,
    RoutingPriority,
    optimize,
)

if TYPE_CHECKING:
    from cooperative_clearing.modules.clearing.stress.contingency import Comparison
    from cooperative_clearing.modules.clearing.stress.joint import (
        JointExperiment,
        JointTrial,
        Strategy,
    )


@dataclass(frozen=True)
class Schedule:
    """One opening per month, plus an outlook after the final close."""

    predicted: list[list[int]]
    reserved: list[list[int]]
    changes: list[list[bool]]
    outlook: list[list[int]]
    flexible: list[list[int]] | None = None
    comparison: Comparison = "ISSUED"
    reference: list[list[Observation]] | None = None
    calibration: list[Calibration] | None = None
    skip_month: int | None = None

    def available(
        self, k: int, capacity: int, booked: list[int] | None = None
    ) -> list[int]:
        if self.flexible is None:
            return [capacity] * len(self.reserved[k])
        return [
            min(capacity, r + h)
            for r, h in zip(booked or self.reserved[k], self.flexible[k], strict=True)
        ]


def outcome(trial: JointTrial) -> ForecastOutcome:
    f, d = trial.forecast, trial.demand
    assert f and f.costs and d and d.priority
    return ForecastOutcome(
        f.error,
        f.shortfall,
        f.costs,
        trial.produced,
        f.current,
        d.totals.additional,
        d.totals.recovered,
        d.totals.waiting,
        d.totals.lost,
        d.net_margin,
        d.priority.value,
        f.physical,
        f.emergency,
        f.economics,
    )


def forecast_pair(
    spec: JointExperiment,
    base: JointTrial,
    local: RoutingState,
    ledger: OrderLedger,
    capacity: int,
    schedule: Schedule,
    comparison: RoutingState | None = None,
) -> tuple[JointTrial, JointTrial]:
    """Only the funded base is shared. Each replay owns its queue and account history."""
    assert spec.demand
    t = local.terms
    control = base.mode == "LOCAL_CONTROL"
    reference: Strategy = "FORECAST_CONTROL" if control else "FORECAST"
    release: Strategy = "RESERVED_CONTROL" if control else "RESERVED"
    trials = []
    peer = ledger
    for mode in (reference, release):
        booked = DemandBook(
            spec.demand,
            len(local.goods),
            prioritize=True,
            price=t.price,
            cost=t.raw + t.wage,
            freight=t.freight,
            reference=reference if mode == release else base.mode,
            peer=peer,
            local=ledger if mode == release else None,
        )
        assert booked.ledger
        trials.append(
            planned_trial(spec, mode, base, local, booked, capacity, schedule, comparison)
        )
        peer = booked.ledger
    return trials[0], trials[1]


def planned_trial(
    spec: JointExperiment,
    mode: Strategy,
    base: JointTrial,
    local: RoutingState,
    book: DemandBook,
    capacity: int,
    schedule: Schedule,
    comparison: RoutingState | None,
) -> JointTrial:
    """Read only the coincident base close, with a separate account for extra work."""
    order = book.policy.priority
    assert order and order.forecast and book.ledger and book.ledger.peer
    policy = order.forecast
    count = len(local.goods)
    lines = range(count)
    rules, t = local.rules, local.terms
    assert rules.sharing
    state = RoutingState(rules, t, mode)
    release = mode.startswith("RESERVED")
    income = 2 * spec.income * (10000 - spec.demand_cut_bps) // 10000
    pledged = {}
    contributed = [Decimal(0)] * count
    if spec.contingency and spec.contingency.economics and schedule.comparison != "PRODUCER_ONLY":
        assert policy.revision
        # Earlier returns cannot spend the funds reserved for future buyer invoices.
        booking = Decimal(t.price * policy.revision.booking_bps).scaleb(-4)
        income -= spec.contingency.economics.buyer_limit(t.price, booking)
        funding = spec.contingency.economics.funding
        if funding and schedule.comparison not in ("SELF_FUNDED", "INVOICED"):
            pledged = {p.line - 1: p for p in funding.pledges or () if p.role == "buyer"}
            if (funding.pool and schedule.comparison != "NO_POOL"
                    and (booking or any(spec.contingency.economics.standby_bps or ()))):
                pledged.update(
                    (p.line - 1, p) for p in funding.pool.contributors or () if p.role == "buyer"
                )
    supply = count * capacity * (10000 - spec.raw_cut_bps) // 10000
    prior_returns = [0] * count
    paid = [0] * count
    wages = [0] * count
    gains = [0] * count
    usage: list[list[CapacityUse]] = []
    costs: list[list[ReservationCost]] = []
    physical: list[CapacityResult] = []
    incidents: list[Emergency] = []
    accounts: list[EconomicMonth] = []
    history = []
    prior = eligible = affordable = 0
    advanced = 0
    for k, row in enumerate(base.timeline):
        assert row.routing and row.coordination
        predicted = schedule.predicted[k]
        reserve = schedule.reserved[k]
        if row.incident and row.incident.economics and row.incident.economics.funding:
            reserve = [r.reserved for r in row.incident.economics.funding.lines]
        arrivals = spec.orders(k + 1)
        sold, room = local.openings[k]
        wallet = local.wallets[k]
        # A new arrival above forecast takes its place before any extra order.
        available = schedule.available(k, capacity, reserve)
        early = [0] * count
        supplied = [0] * count
        surviving = reserve
        incident = row.incident
        if incident:
            incidents.append(incident.totals)
            if incident.economics:
                accounts.append(incident.economics)
                if incident.economics.funding:
                    if pool := incident.economics.funding.pool:
                        for transfer in pool.donors:
                            if transfer.role == "buyer":
                                contributed[transfer.line - 1] += transfer.deposit
                    for gift in incident.economics.funding.gifts:
                        if gift.role == "buyer":
                            contributed[gift.line - 1] += gift.amount
            advanced += incident.totals.made
            early = [line.received for line in incident.lines]
            supplied = [line.made for line in incident.lines]
            surviving = [reserve[i] - line.broken for i, line in enumerate(incident.lines)]
            for i, line in enumerate(incident.lines):
                if line.physical_denied or line.unfunded:
                    available[i] = surviving[i] + line.granted
                else:
                    # Only exercised named slots supplement the ordinary quota.
                    available[i] = min(line.installed, available[i] + supplied[i])
        denied = [max(0, arrivals[i] - available[i]) for i in lines]
        protected = [min(available[i], max(arrivals[i], surviving[i])) for i in lines]
        quotas = [min(policy.max_extra, available[i] - protected[i]) for i in lines]
        stock = free_stock(row.stock, supply, capacity * count)
        positions = {}
        jobs = []
        urgent = {}
        entry = {}
        target = {}
        locked = {}
        active: dict[str, int] = {}
        lapsed: dict[str, int] = {}
        offered = budgeted = 0
        for i in lines:
            name = str(i)
            # No release of prepaid inputs, recirculation of wages or producer
            # margin. The maker must have money at the original cutoff.
            spare = quotas[i] - supplied[i]
            if spare < 0:
                raise AssertionError("advance assignment exceeded available slots")
            positions[name] = Position(room[i], capacity=spare, line_capacity=spare)
            # Compute current replacements exactly as in the no-return twin.
            # Prior returns cannot consume the worst-case new-order budget.
            guard = 0
            if pledge := pledged.get(i):
                remaining = max(
                    0, (pledge.through or spec.months) - max(row.month, pledge.start - 1)
                )
                guard = min(remaining * pledge.monthly, ceil(pledge.limit - contributed[i]))
            spendable = free_wallet(
                wallet[i],
                paid=paid[i] - prior_returns[i],
                closing_wage=t.wage * (sold[i - 1] + supplied[i - 1]),
                months=max(spec.months - row.month, policy.horizon),
                price=t.price,
                capacity=capacity,
                income=income,
                floor=rules.sharing.floor(t.price, wallet[i]) + guard,
            )
            positions[f"b{i}"] = Position(spendable)
            served = sold[i] + early[i]
            missing = arrivals[i] - served
            jobs.append(Job(name, f"b{i}", missing))
            rush, first, share = order.tiers(i, k + 1, arrivals[i])
            urgent[name] = max(0, rush - served)
            entry[name] = max(0, first - served)
            target[name] = max(0, share - served)
            locked[f"b{i}"] = prior_returns[i]
            old, retry = book.supplemental(i)
            offered += old + retry
            budgeted += min(
                old + retry, max(0, (spendable - prior_returns[i]) // t.price - missing)
            )
            if old and release:
                active[name] = old
            if retry and release:
                lapsed[name] = retry
        eligible += offered
        affordable += budgeted
        result = optimize(
            t,
            positions,
            jobs,
            stock,
            state.links,
            priority=RoutingPriority(urgent, entry, target, locked, 0),
            additional=active,
            reorders=lapsed,
            search=16384,
        )
        used = supplied.copy()
        received = early.copy()
        for move in result.moves:
            assert move.kind == "SPOT"
            maker = int(move.source)
            used[maker] += move.lots
            received[int(move.producer)] += move.lots
            wages[(maker + 1) % count] += t.wage * move.lots
        current = [min(jobs[i].missing + early[i], received[i]) for i in lines]
        # Only deliveries above the physically possible own volume count as
        # substitutions for unavailable machinery, after funded current gaps.
        diverted = [max(early[i], sold[i] + current[i] - available[i]) for i in lines]
        financed = sum(current) - sum(diverted)
        for i in lines:
            ch = result.changes[str(i)]
            gains[i] += ch.received - ch.spent
            paid[i] += result.changes[f"b{i}"].spent
            prior_returns[i] += (received[i] - current[i]) * t.price
            wage = t.wage * (sold[i - 1] + supplied[i - 1])
            if used[i] > quotas[i] or gains[i] < 0 or paid[i] > wallet[i] - wage:
                raise AssertionError("unfunded extra production")
        state.margin = sum(gains) + advanced * (t.price - t.wage - t.raw - t.freight)
        state.wallets.append([wallet[i] - paid[i] + wages[i] for i in lines])
        # Additional goods offset the purchase at its price in the personal
        # position. Wages and maker surplus are retained outside the base plan.
        state.positions.append(
            [x + y for x, y in zip(local.positions[k], gains + wages, strict=True)]
        )
        routing = replace(
            row.routing,
            replaced=result.filled + sum(early),
            spot=result.spot + sum(early),
            freight=result.freight + sum(early) * t.freight,
            optimal=result.optimal,
        )
        state.history.append(routing)
        minimum = [
            arrivals[i]
            if denied[i]
            else max(book.ledger.peer.history[k][i].immediate, min(arrivals[i], reserve[i]))
            for i in lines
        ]
        demand = book.close(arrivals, [sold[i] + received[i] for i in lines], 0, minimum=minimum)
        if (
            not demand.priority
            or (demand.priority.displaced and (release or comparison is None))
            or (demand.priority.local_shortfall and comparison is None)
            or demand.additional + sum(current) != result.filled + sum(early)
            or not 0 <= financed <= row.finance_gap
            or any(sold[i] + used[i] > available[i] or diverted[i] > denied[i] for i in lines)
            or result.spot != result.filled
            or prior + row.delivered > capacity * count
        ):
            raise AssertionError("displaced sale or invalid stock replacement")
        usage.append(
            [
                CapacityUse(
                    capacity,
                    predicted[i],
                    abs(arrivals[i] - predicted[i]),
                    max(0, arrivals[i] - surviving[i]),
                    reserve[i],
                    protected[i],
                    quotas[i],
                    used[i],
                    received[i],
                    current[i],
                )
                for i in lines
            ]
        )
        details = None
        if schedule.flexible is not None or incident:
            # Local lots are delivered first. Each subsequent lot belongs to
            # its actual maker, including the wait discount of that buyer.
            offsets = [sold[i] + early[i] for i in lines]
            loss = [0] * count
            for move in result.moves:
                buyer = int(move.producer)
                first = offsets[buyer]
                offsets[buyer] += move.lots
                loss[int(move.source)] += sum(book.wait_by_lot[buyer][first : offsets[buyer]])
            details = [
                CapacityResult(
                    flexible=schedule.flexible[k][i] if schedule.flexible else capacity,
                    available=available[i],
                    own=sold[i],
                    requested=usage[-1][i].shortfall,
                    granted=protected[i] - surviving[i],
                    denied=denied[i],
                    rerouted=diverted[i],
                    unmet=denied[i] - diverted[i],
                    quota=quotas[i],
                    used=used[i],
                    earned=(t.price - t.raw - t.wage - t.freight) * used[i]
                    - Decimal(loss[i] * t.price).scaleb(-4),
                )
                for i in lines
            ]
            physical.append(summarize(details))
        if policy.revision:
            costs.append(
                [
                    reservation_cost(
                        policy.revision,
                        usage[-1][i],
                        arrivals[i],
                        schedule.changes[k][i],
                        t.price,
                        policy.max_extra,
                        granted=protected[i] - surviving[i],
                        standby=incident.lines[i].standby if incident else 0,
                        exercised=supplied[i],
                        broken=incident.lines[i].broken if incident else 0,
                        standby_cost=incident.lines[i].standby_cost if incident else None,
                    )
                    for i in lines
                ]
            )
        month = ForecastMonth(
            **vars(total(usage[-1])),
            physical=physical[-1] if physical else None,
            lines=details,
            costs=sum_costs(costs[-1]) if costs else None,
            outlook=schedule.outlook[k + 1],
            free_stock=stock,
            eligible=offered,
            affordable=budgeted,
            spent=sum(paid) + advanced * t.price,
            wages=sum(wages) + advanced * t.wage,
            maker_surplus=state.margin,
        )
        history.append(
            replace(
                row,
                forecast=month,
                demand=demand,
                routing=routing,
                produced=row.produced + result.filled,
                finance_gap=row.finance_gap - financed,
                capacity_gap=month.physical.unmet if incident and month.physical else None,
                stock=row.stock - result.spot,
                delivered=row.delivered + prior,
                cash=row.cash + sum(gains),
                wallet=sum(state.wallets[-1]),
            )
        )
        # Even a stressed shipment will refill precisely the released space.
        prior = result.spot
    buyers = [total(list(v)) for v in zip(*usage, strict=True)]
    line_costs = [sum_costs(list(v)) for v in zip(*costs, strict=True)] if costs else None
    summary = ForecastAudit(
        **vars(total(buyers)),
        physical=summarize(physical) if physical else None,
        emergency=aggregate(incidents, successive=True) if incidents else None,
        economics=summarize_accounts(accounts) if accounts else None,
        costs=sum_costs(line_costs) if line_costs else None,
        line_costs=line_costs,
        buyers=buyers,
        eligible=eligible,
        affordable=affordable,
        outlook=schedule.outlook[-1],
    )
    audit = state.audit(comparison or local)
    return replace(
        base,
        mode=mode,
        produced=base.produced + summary.used - advanced,
        finance_gap=sum(m.finance_gap for m in history),
        timeline=history,
        audit=audit,
        forecast=summary,
        demand=book.audit(
            state.margin,
            audit.freight + audit.storage,
            capacity_cost=summary.costs.total if summary.costs else Decimal(0),
        ),
    )
