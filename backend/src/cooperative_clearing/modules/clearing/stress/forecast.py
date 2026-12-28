"""Reserve lines on a funded local schedule and run only independent extra work."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from cooperative_clearing.modules.clearing.stress.redistribution import RoutingState
from cooperative_clearing.modules.risk.domain.deferred_demand import DemandBook
from cooperative_clearing.modules.risk.domain.demand_forecast import (
    CapacityUse,
    DemandForecaster,
    ForecastAudit,
    ForecastMonth,
    free_stock,
    free_wallet,
    total,
)
from cooperative_clearing.modules.risk.domain.redistribution import (
    Job,
    Position,
    RoutingPriority,
    optimize,
)

if TYPE_CHECKING:
    from cooperative_clearing.modules.clearing.stress.joint import (
        JointExperiment,
        JointTrial,
        Strategy,
    )


def planned_trial(
    spec: JointExperiment,
    mode: Strategy,
    base: JointTrial,
    local: RoutingState,
    book: DemandBook,
    capacity: int,
) -> JointTrial:
    """Read only the coincident base close, with a separate account for extra work."""
    order = book.policy.priority
    assert order and order.forecast and book.ledger and book.ledger.peer
    policy = order.forecast
    count = len(local.goods)
    lines = range(count)
    forecast = DemandForecaster(policy, [order.start(i) for i in lines], capacity)
    rules, t = local.rules, local.terms
    assert rules.sharing
    state = RoutingState(rules, t, mode)
    release = mode.startswith("RESERVED")
    income = 2 * spec.income * (10000 - spec.demand_cut_bps) // 10000
    supply = count * capacity * (10000 - spec.raw_cut_bps) // 10000
    prior_returns = [0] * count
    paid = [0] * count
    wages = [0] * count
    gains = [0] * count
    usage: list[list[CapacityUse]] = []
    history = []
    prior = eligible = affordable = 0
    for k, row in enumerate(base.timeline):
        assert row.routing and row.coordination
        predicted = forecast.outlook()[0]
        reserve = forecast.reserve()
        arrivals = spec.orders(k + 1)
        sold, room = local.openings[k]
        wallet = local.wallets[k]
        # A new arrival above forecast takes its place before any extra order.
        protected = [max(arrivals[i], reserve[i]) for i in lines]
        quotas = [min(policy.max_extra, capacity - n) for n in protected]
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
            positions[name] = Position(room[i], capacity=quotas[i], line_capacity=quotas[i])
            # Compute current replacements exactly as in the no-return twin.
            # Prior returns cannot consume the worst-case new-order budget.
            spendable = free_wallet(
                wallet[i],
                paid=paid[i] - prior_returns[i],
                closing_wage=t.wage * sold[i - 1],
                months=max(spec.months - row.month, policy.horizon),
                price=t.price,
                capacity=capacity,
                income=income,
                floor=rules.sharing.floor(t.price, wallet[i]),
            )
            positions[f"b{i}"] = Position(spendable)
            missing = arrivals[i] - sold[i]
            jobs.append(Job(name, f"b{i}", missing))
            rush, first, share = order.tiers(i, k + 1, arrivals[i])
            urgent[name] = max(0, rush - sold[i])
            entry[name] = max(0, first - sold[i])
            target[name] = max(0, share - sold[i])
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
        used = [0] * count
        received = [0] * count
        for move in result.moves:
            assert move.kind == "SPOT"
            maker = int(move.source)
            used[maker] += move.lots
            received[int(move.producer)] += move.lots
            wages[(maker + 1) % count] += t.wage * move.lots
        current = [min(jobs[i].missing, received[i]) for i in lines]
        for i in lines:
            ch = result.changes[str(i)]
            gains[i] += ch.received - ch.spent
            paid[i] += result.changes[f"b{i}"].spent
            prior_returns[i] += (received[i] - current[i]) * t.price
            if used[i] > quotas[i] or gains[i] < 0 or paid[i] > wallet[i] - t.wage * sold[i - 1]:
                raise AssertionError("unfunded extra production")
        state.margin = sum(gains)
        state.wallets.append([wallet[i] - paid[i] + wages[i] for i in lines])
        # Additional goods offset the purchase at its price in the personal
        # position. Wages and maker surplus are retained outside the base plan.
        state.positions.append(
            [x + y for x, y in zip(local.positions[k], gains + wages, strict=True)]
        )
        routing = replace(
            row.routing,
            replaced=result.filled,
            spot=result.spot,
            freight=result.freight,
            optimal=result.optimal,
        )
        state.history.append(routing)
        minimum = [
            max(book.ledger.peer.history[k][i].immediate, min(arrivals[i], reserve[i]))
            for i in lines
        ]
        demand = book.close(arrivals, [sold[i] + received[i] for i in lines], 0, minimum=minimum)
        if (
            not demand.priority
            or demand.priority.displaced
            or demand.priority.local_shortfall
            or demand.additional + sum(current) != result.filled
            or sum(current) > row.finance_gap
            or result.spot != result.filled
            or prior + row.delivered > capacity * count
        ):
            raise AssertionError("displaced sale or invalid stock replacement")
        forecast.record(arrivals)
        usage.append(
            [
                CapacityUse(
                    capacity,
                    predicted[i],
                    abs(arrivals[i] - predicted[i]),
                    max(0, arrivals[i] - reserve[i]),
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
        month = ForecastMonth(
            **vars(total(usage[-1])),
            outlook=list(map(sum, forecast.outlook())),
            free_stock=stock,
            eligible=offered,
            affordable=budgeted,
            spent=sum(paid),
            wages=sum(wages),
            maker_surplus=sum(gains),
        )
        history.append(
            replace(
                row,
                forecast=month,
                demand=demand,
                routing=routing,
                produced=row.produced + result.filled,
                finance_gap=row.finance_gap - sum(current),
                stock=row.stock - result.spot,
                delivered=row.delivered + prior,
                cash=row.cash + sum(gains),
                wallet=sum(state.wallets[-1]),
            )
        )
        # Even a stressed shipment will refill precisely the released space.
        prior = result.spot
    buyers = [total(list(v)) for v in zip(*usage, strict=True)]
    summary = ForecastAudit(
        **vars(total(buyers)),
        buyers=buyers,
        eligible=eligible,
        affordable=affordable,
        outlook=list(map(sum, forecast.outlook())),
    )
    audit = state.audit(local)
    return replace(
        base,
        mode=mode,
        produced=base.produced + summary.used,
        finance_gap=base.finance_gap - summary.current,
        timeline=history,
        audit=audit,
        forecast=summary,
        demand=book.audit(state.margin, audit.freight + audit.storage),
    )
