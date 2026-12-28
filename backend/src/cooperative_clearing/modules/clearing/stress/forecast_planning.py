"""Compare capacity policies on the same funded calendar, then replay the issued schedule."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

from cooperative_clearing.modules.clearing.stress.forecast import Schedule, outcome
from cooperative_clearing.modules.risk.domain.backup_economics import Observation
from cooperative_clearing.modules.risk.domain.booking_funding import (
    Calibration,
    Realization,
    calibrate,
)
from cooperative_clearing.modules.risk.domain.capacity_stability import CapacityResult
from cooperative_clearing.modules.risk.domain.demand_forecast import (
    CancellationImpact,
    ContingencyAudit,
    DemandForecaster,
    ForecastPolicy,
    ForecastStress,
    MethodOutcome,
    ReserveReview,
    SelectionAudit,
    StabilityAudit,
)
from cooperative_clearing.modules.risk.domain.forecast_selection import (
    METHODS,
    ForecastChoice,
    LineReservation,
    Method,
    SelectionPolicy,
    SpareCapacity,
    choose_method,
    reserve_line,
)

if TYPE_CHECKING:
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, JointTrial
    from cooperative_clearing.modules.risk.domain.redistribution import Terms


def _project(
    model: DemandForecaster,
    spec: JointExperiment,
    price: int,
    spare: list[SpareCapacity] | None = None,
    observations: list[list[CapacityResult]] | None = None,
    margin: int = 0,
) -> tuple[Schedule, list[list[LineReservation]]]:
    offers = []
    fee = model.policy.revision
    stable = fee.selection.stability if fee and fee.selection else None
    plan = Schedule([], [], [], [], [] if stable else None)
    for month in range(1, spec.months + 2):
        future = model.outlook()
        plan.outlook.append(list(map(sum, future)))
        predicted = future[0]
        if spare is not None:
            assert fee and fee.selection
            first = max(0, month - 1 - fee.selection.lookback)
            lines = [
                reserve_line(
                    fee.selection,
                    predicted=predicted[i],
                    errors=[row[i] for row in model.errors[start - 1 :]],
                    capacity=model.capacity,
                    month=month,
                    start=start,
                    price=price,
                    booking_bps=fee.booking_bps,
                    rush_bps=fee.rush_bps,
                    spare=spare[month - 1],
                    max_extra=model.policy.max_extra,
                    history=[row[i] for row in observations[first : month - 1]]
                    if observations is not None
                    else None,
                    flexible=[row[i] for row in plan.flexible[first:]]
                    if plan.flexible is not None
                    else None,
                    margin=margin,
                )
                for i, start in enumerate(model.starts)
            ]
            offers.append(lines)
            reserved = [line.reserved for line in lines]
        else:
            reserved = model.reserve()
        if month <= spec.months:
            plan.predicted.append(predicted)
            plan.reserved.append(reserved)
            if stable and plan.flexible is not None:
                plan.flexible.append(stable.observed(month, len(model.starts)))
            # This close may change only the next issue, even for the last-observation model.
            plan.changes.append(model.record(spec.orders(month)))
    return plan, offers


def _settled_values(trial: JointTrial, terms: Terms) -> list[Decimal]:
    """Decompose the same delivered value used in OrderLedger.audit by settlement date."""
    values = []
    for row in trial.timeline:
        assert row.demand and row.demand.priority and row.routing
        assert row.forecast and row.forecast.costs
        values.append(
            (terms.price - terms.raw - terms.wage) * row.produced
            - row.demand.priority.wait_loss
            - row.routing.freight
            - row.routing.storage
            - row.demand.cost
            - row.forecast.costs.total
        )
    if sum(values) != outcome(trial).value:
        raise AssertionError("monthly forecast values do not reconcile")
    return values


def _spare_history(manual: JointTrial, terms: Terms, window: int) -> list[SpareCapacity]:
    """Value a free slot using only previously closed releases of the stage 28 plan."""
    evidence = [SpareCapacity(0, Decimal(0))]
    months = []
    for row in manual.timeline:
        assert row.forecast and row.routing and row.demand and row.demand.priority
        earned = (
            row.forecast.physical.earned
            if row.forecast.physical
            else (
                (terms.price - terms.raw - terms.wage) * row.forecast.used
                - row.routing.freight
                - row.demand.priority.wait_loss
            )
        )
        months.append(SpareCapacity(row.forecast.quota, earned))
        recent = months[-window:]
        evidence.append(
            SpareCapacity(
                sum(m.slots for m in recent),
                max(Decimal(0), sum((m.value for m in recent), Decimal(0))),
            )
        )
    return evidence


def _select(
    spec: JointExperiment,
    p: ForecastPolicy,
    starts: list[int],
    capacity: int,
    terms: Terms,
    replay: Callable[[Schedule], JointTrial],
    manual: JointTrial,
    *,
    pooled: bool = False,
) -> tuple[Schedule, SelectionAudit]:
    assert p.revision and p.revision.selection
    rule = p.revision.selection
    spare = _spare_history(manual, terms, rule.lookback)
    observations = None
    if rule.stability and not pooled:
        observations = []
        for row in manual.timeline:
            assert row.forecast and row.forecast.lines
            observations.append(row.forecast.lines)
    plans = {}
    offers = {}
    results = []
    values = {}
    for method in METHODS:
        candidate = model_policy(p, method)
        forecaster = DemandForecaster(candidate, starts, capacity)
        plans[method], offers[method] = _project(
            forecaster, spec, terms.price, spare, observations, terms.price - terms.raw - terms.wage
        )
        trial = replay(plans[method])
        results.append(MethodOutcome(method, outcome(trial)))
        values[method] = _settled_values(trial, terms)

    def issue(policy: SelectionPolicy) -> tuple[Schedule, SelectionAudit]:
        return _issue(
            spec, starts, policy, terms.price, plans, offers, values, spare, manual, results
        )

    issued, audit = issue(rule)
    if not rule.stability or pooled:
        return issued, audit
    # Change one assumption at a time. Only a change in the valuation rule
    # requires rebuilding the candidates and their independent score histories.
    free, free_audit = issue(rule.model_copy(update={"stability": None}))
    group, _ = _select(spec, p, starts, capacity, terms, replay, manual, pooled=True)
    reviews = [c.review.reason for c in audit.timeline if c.review]
    stability = StabilityAudit(
        unguarded=outcome(replay(free)),
        unguarded_switches=free_audit.switches,
        pooled=outcome(replay(group)),
        unrestricted=outcome(replay(replace(issued, flexible=None))),
        prevented=reviews.count("HOLD") + reviews.count("FRAGILE"),
        fallbacks=reviews.count("FALLBACK"),
    )
    return issued, replace(audit, stability=stability)


def _issue(
    spec: JointExperiment,
    starts: list[int],
    rule: SelectionPolicy,
    price: int,
    plans: dict[Method, Schedule],
    offers: dict[Method, list[list[LineReservation]]],
    values: dict[Method, list[Decimal]],
    spare: list[SpareCapacity],
    manual: JointTrial,
    results: list[MethodOutcome],
) -> tuple[Schedule, SelectionAudit]:
    issued = Schedule([], [], [], [], plans["WINDOW"].flexible)
    choices: list[ForecastChoice] = []
    settled: list[dict[Method, Decimal]] = []
    previous: Method = "WINDOW"
    evaluated = covered = width = sufficient = held = 0
    for k in range(spec.months + 1):
        choice = choose_method(
            rule, previous, settled, price, {m: offers[m][k] for m in METHODS}, spare[k], held
        )
        previous = choice.method
        plan = plans[previous]
        issued.outlook.append(plan.outlook[k])
        if k == spec.months:
            break
        choices.append(choice)
        issued.predicted.append(plan.predicted[k])
        issued.reserved.append(plan.reserved[k])
        issued.changes.append(plan.changes[k])
        # Only now expose this month's deliveries, charges and actual demand.
        if k + 1 >= min(starts):
            settled.append({m: values[m][k] for m in METHODS})
            held = 1 if choice.switched else held + 1
        for i, actual in enumerate(spec.orders(k + 1)):
            if k + 1 >= starts[i]:
                line = choice.lines[i]
                evaluated += 1
                covered += int(line.lower <= actual <= line.upper)
                width += line.upper - line.lower
                sufficient += int(actual <= line.reserved)
    return issued, SelectionAudit(
        manual=outcome(manual),
        methods=results,
        timeline=choices,
        next_month=choice,
        switches=sum(c.switched for c in choices),
        evaluated=evaluated,
        covered=covered,
        width=width,
        sufficient=sufficient,
    )


def model_policy(policy: ForecastPolicy, method: Method) -> ForecastPolicy:
    assert policy.revision
    if method == "REVISED":
        return policy
    fixed = policy.revision.model_copy(update={"confirm": 0})
    if method == "LAST":
        return policy.model_copy(update={"revision": fixed, "window": 1, "season": 0})
    return policy.model_copy(update={"revision": fixed})


def _observations(spec: JointExperiment, trial: JointTrial) -> list[list[Observation]]:
    """Reference without advance assignments, independent of each candidate's routes."""
    history = []
    for row in trial.timeline:
        assert row.incident and row.forecast and row.forecast.lines
        arrivals = spec.orders(row.month)
        history.append([
            Observation(
                line.denied,
                line.unmet,
                0 if line.denied else max(0, row.incident.lines[i].installed - arrivals[i]),
                line.quota,
                line.earned,
                arrivals[i],
                line.requested,
                line.granted,
                line.own,
            )
            for i, line in enumerate(row.forecast.lines)
        ])
    return history


def _calibration(
    spec: JointExperiment, terms: Terms, raw: JointTrial, reactive: JointTrial
) -> list[Calibration]:
    """The unfitted manual pair keeps reporting outcomes even after the live plan abstains."""
    assert spec.contingency and spec.contingency.economics
    policy = spec.contingency.economics.funding
    assert policy
    history: list[Realization] = []
    factors = []
    for row, value, baseline in zip(
        raw.timeline, _settled_values(raw, terms), _settled_values(reactive, terms), strict=True
    ):
        factors.append(calibrate(policy, history))
        assert row.incident and row.incident.economics
        selected = row.incident.economics.decision.selected
        # Include non-exercise and failures, excluding dates with no booked backup.
        forecast = sum((q.net + q.fee for q in selected), Decimal(0))
        gross = value - baseline + row.incident.totals.standby_cost
        history.append(Realization(len(selected), forecast, gross if selected else Decimal(0)))
    return factors


def _review_pool(
    schedule: Schedule,
    issued: JointTrial,
    replay: Callable[[Schedule], JointTrial],
    terms: Terms,
    horizon: int,
) -> ReserveReview:
    """Cancel just the first funded rescue. Subsequent decisions follow their own ledger."""
    impacts = []
    for index, row in enumerate(issued.timeline):
        assert row.incident and row.incident.economics and row.incident.economics.funding
        pool = row.incident.economics.funding.pool
        if not pool or not pool.spent:
            continue
        skipped = replay(replace(schedule, skip_month=row.month))
        values, alternate = _settled_values(issued, terms), _settled_values(skipped, terms)
        if issued.timeline[:index] != skipped.timeline[:index]:
            raise AssertionError("future cancellation changed an earlier close")
        gain, produced, extra = Decimal(0), 0, Decimal(0)
        for k in range(index, min(len(values), index + horizon)):
            actual, other = issued.timeline[k], skipped.timeline[k]
            assert actual.forecast and actual.forecast.costs
            assert other.forecast and other.forecast.costs
            months = k - index + 1
            gain += values[k] - alternate[k]
            produced += actual.produced - other.produced
            extra += other.forecast.costs.rush - actual.forecast.costs.rush
            estimate = sum((q.effect(months) for q in pool.claims if q.paid), Decimal(0))
            impacts.append(CancellationImpact(row.month, months, estimate, gain, produced, extra))
        break
    return ReserveReview(
        outcome(replay(replace(schedule, comparison="NO_POOL"))),
        outcome(replay(replace(schedule, comparison="IMMEDIATE"))),
        outcome(replay(replace(schedule, comparison="ROTATION"))),
        impacts,
    )


def plan_forecasts(
    spec: JointExperiment,
    terms: Terms,
    count: int,
    capacity: int,
    simulate: Callable[[Schedule], tuple[JointTrial, JointTrial]],
) -> tuple[tuple[JointTrial, JointTrial], Schedule, ForecastStress | None]:
    assert spec.demand and spec.demand.priority
    order = spec.demand.priority
    policy = order.forecast
    assert policy
    starts = [order.start(i) for i in range(count)]

    forecast = DemandForecaster(policy, starts, capacity)
    manual, _ = _project(forecast, spec, terms.price)
    economic = spec.contingency and spec.contingency.economics
    funded = economic and economic.funding
    reference = None
    calibration = None
    if economic:
        history = simulate(replace(manual, comparison="REACTIVE"))[1]
        reference = _observations(spec, history)
        manual = replace(manual, reference=reference)
        if funded:
            raw = simulate(replace(manual, comparison="UNCALIBRATED"))[1]
            calibration = _calibration(spec, terms, raw, history)
            manual = replace(manual, calibration=calibration)

    def replay(schedule: Schedule) -> JointTrial:
        return simulate(replace(schedule, reference=reference, calibration=calibration))[1]

    original = simulate(manual)
    if not policy.revision:
        return original, manual, None

    selection = None
    planned, schedule = original, manual
    if policy.revision.selection:
        schedule, selection = _select(spec, policy, starts, capacity, terms, replay, original[1])
        schedule = replace(schedule, reference=reference, calibration=calibration)
        # Start with an empty queue and wallet history. Never splice realized shadow rows.
        planned = simulate(schedule)

    static = original[1]
    if policy.revision.confirm:
        fixed = DemandForecaster(model_policy(policy, "WINDOW"), starts, capacity)
        static = replay(_project(fixed, spec, terms.price)[0])
    # Hindsight is computed separately and never competes for a place in the schedule.
    actual = [spec.orders(k + 1) for k in range(spec.months)]
    exact = Schedule(
        actual, actual, [[False] * len(starts) for _ in actual], manual.outlook, manual.flexible
    )
    contingency = None
    if spec.contingency:
        # Freeze proposed primary seats and signals. Actual prepayments depend on each ledger.
        contingency = ContingencyAudit(
            reactive=outcome(replay(replace(schedule, comparison="REACTIVE"))),
            zero_budget=outcome(replay(replace(schedule, comparison="ZERO_BUDGET"))),
            external=outcome(replay(replace(schedule, comparison="EXTERNAL"))),
            intact=outcome(replay(replace(schedule, comparison="INTACT"))),
            unfiltered=outcome(replay(replace(schedule, comparison="UNFILTERED")))
            if economic else None,
            blind=outcome(replay(replace(schedule, comparison="BLIND"))) if economic else None,
            retained=outcome(replay(replace(schedule, comparison="RETAINED")))
            if economic else None,
            producer_only=outcome(replay(replace(schedule, comparison="PRODUCER_ONLY")))
            if economic else None,
            uncalibrated=outcome(replay(replace(schedule, comparison="UNCALIBRATED")))
            if funded else None,
            prior_only=outcome(replay(replace(schedule, comparison="PRIOR_ONLY")))
            if funded else None,
            self_funded=outcome(replay(replace(schedule, comparison="SELF_FUNDED")))
            if funded else None,
            invoiced=outcome(replay(replace(schedule, comparison="INVOICED")))
            if funded else None,
        )
    return (
        planned,
        schedule,
        ForecastStress(
            static=outcome(static),
            issued=outcome(planned[1]),
            exact=outcome(replay(exact)),
            selection=selection,
            contingency=contingency,
            pool=_review_pool(schedule, planned[1], replay, terms, funded.pool.horizon)
            if funded and funded.pool else None,
        ),
    )
