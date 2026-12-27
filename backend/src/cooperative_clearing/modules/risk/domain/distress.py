"""Closed cash and principal ledgers for a protracted stop and a possible relapse."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

from cooperative_clearing.modules.clearing.domain.arrears import (
    Arrears,
    Settlement,
    aging,
    settle_period,
)
from cooperative_clearing.modules.clearing.domain.early_warning import Payment, trace_payments
from cooperative_clearing.modules.risk.domain.adaptive_reserve import PortfolioPeak, assess_reserve
from cooperative_clearing.modules.risk.domain.rehabilitation import Trial, WorkoutImpact
from cooperative_clearing.modules.risk.domain.reserve import ZERO, ReserveRules, _units
from cooperative_clearing.modules.risk.domain.types import exact_amount, risk_error


@dataclass(frozen=True, slots=True)
class Window:
    start: date
    end: date
    contracts: list[Payment]
    stops: set[str]
    alternatives: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class DistressPeriod:
    shock: bool
    during_recovery: bool
    opening: Decimal
    inflow: Decimal
    settled_holds: Decimal
    paid: Decimal
    closing: Decimal
    opening_cash: Decimal
    closing_cash: Decimal
    opening_arrears: Decimal
    deferred: Decimal
    new_due: Decimal
    old_paid: Decimal
    new_paid: Decimal
    old_unpaid: Decimal
    new_unpaid: Decimal
    arrears: Decimal
    before_support: Decimal
    debtors: int
    persistent_debtors: int
    oldest_days: int
    workout: WorkoutImpact | None = None


@dataclass(frozen=True, slots=True)
class Control:
    arrears: Decimal
    over_horizon: Decimal
    recovered: int
    deferred: Decimal
    reserve_paid: Decimal


@dataclass(frozen=True, slots=True)
class DistressReport:
    periods: list[DistressPeriod]
    final_arrears: Arrears
    longest_streak: int
    relapse_during_recovery: bool
    restoration_target: Decimal
    restoration_gap: Decimal
    periods_to_restore: str | None
    refill: Decimal
    control: Control | None = None


def _sum(rows: list[Payment]) -> Decimal:
    return sum((p.amount for p in rows), ZERO)


def _support(
    window: Window,
    old: list[Payment],
    unpaid: list[Payment],
    stopped: set[str],
    *,
    active: set[str],
    groups: dict[str, str],
    rules: ReserveRules,
    available_balance: Decimal,
    spent: dict[str, Decimal],
    covered: dict[str, Decimal],
    scale: int,
    peak: PortfolioPeak | None,
) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    """Bound support both by the approved calculation and by actual remaining gaps."""
    if not unpaid or available_balance <= rules.protected_floor:
        return {}, {}
    # A past grant has already entered personal cash. Only the uncredited
    # portion remains eligible as a source. The actual debt stays intact.
    blocked = {groups.get(p.payer, p.payer) for p in old}
    rows = [
        replace(p, deadline=window.start, amount=p.amount - covered.get(p.key, ZERO))
        for p in old
        if p.amount > covered.get(p.key, ZERO)
    ] + window.contracts
    if not old and not stopped:
        return {}, {}
    # The standard calculation uses its own fully funded reference schedule.
    # No opening cash from that schedule is transferred into the settlement ledger.
    selected = window.stops if any(p.payer in stopped for p in rows) else set()
    trial, _ = assess_reserve(
        rows,
        active=active,
        groups=groups,
        stops=selected,
        rules=rules,
        balance=available_balance,
        held=ZERO,
        spent=spent,
        covered={},
        scale=scale,
        peak=peak,
    )
    if trial.secondary_after >= trial.secondary_before:
        return {}, {}
    outstanding = {p.key: p.amount for p in unpaid}
    needs: dict[str, Decimal] = defaultdict(Decimal)
    for p in unpaid:
        needs[p.payer] += p.amount
    credits: dict[str, Decimal] = defaultdict(Decimal)
    sources: dict[str, Decimal] = {}
    for grant in trial.grants:
        if grant.group_id in blocked:
            continue
        left = needs[grant.member_id]
        for key, limit in grant.sources.items():
            residual = max(ZERO, outstanding.get(key, ZERO) - covered.get(key, ZERO))
            amount = min(limit, left, residual)
            if amount:
                sources[key] = amount
                credits[grant.member_id] += amount
                left -= amount
    return dict(credits), sources


def project(
    windows: list[Window],
    *,
    active: set[str],
    groups: dict[str, str],
    rules: ReserveRules,
    target: Decimal,
    balance: Decimal,
    holds: dict[str, Decimal],
    spent: dict[str, Decimal],
    covered: dict[str, Decimal],
    paid_sources: dict[str, Decimal],
    scale: int,
    refill: Decimal,
    peak: PortfolioPeak | None = None,
    pause_credit: bool = False,
    cashless: bool = False,
    workout_periods: int = 0,
    credit_bps: int | None = None,
    counter_demand: bool = False,
    on_close: Callable[[Settlement], None] | None = None,
) -> DistressReport:
    """Each window contains only new contracts, plus existing arrears in the first."""
    with localcontext(prec=80):
        rules.validate(scale)
        exact_amount(refill, allow_zero=True)
        step = _units(refill, scale)
        if not 2 <= len(windows) <= 12 or not rules.target <= target <= rules.maximum_target:
            raise risk_error("RESERVE_SCENARIO_INVALID")
        if (workout_periods and not 2 <= workout_periods <= 12) or (
            credit_bps is not None and (pause_credit or not 0 <= credit_bps <= 10000)
        ):
            raise risk_error("RESERVE_SCENARIO_INVALID")
        trial = Trial(
            workout_periods,
            0 if pause_credit else 10000 if credit_bps is None else credit_bps,
            counter_demand,
            scale,
            groups,
        )
        experiment = bool(workout_periods or credit_bps is not None or counter_demand)
        paid_out = spent.copy()
        history = covered.copy()
        first = windows[0]
        original = first.contracts
        overdue = [p for p in original if p.delayed]
        schedule = [replace(p, deadline=max(first.start, p.deadline)) for p in original]
        reference = trace_payments(schedule, buffer=ZERO)
        # Do not impute cash for an amount that was already missed. In the
        # loss scenario the entire initial group has no own funds at entry.
        impaired = {groups.get(m, m) for m in first.stops} if cashless else set()
        cash = {
            m.member_id: ZERO
            if groups.get(m.member_id, m.member_id) in impaired
            else max(ZERO, m.opening_required - m.delayed)
            for m in reference.members
        }
        for p in overdue:
            cash[p.recipient] += min(p.amount, paid_sources.get(p.key, ZERO))
        periods: list[DistressPeriod] = []
        seen = {p.key for p in overdue}
        streak: dict[str, int] = {}
        longest = 0
        in_recovery = False
        has_drawn = False
        members = active | groups.keys()
        for index, window in enumerate(windows):
            if not index:
                window = replace(window, contracts=[p for p in original if not p.delayed])
            new = window.contracts
            if (
                (index and window.start != windows[index - 1].end + timedelta(days=1))
                or not window.stops <= active
                or len({p.key for p in new}) != len(new)
                or any(
                    p.key in seen
                    or p.delayed
                    or not window.start <= p.deadline <= window.end
                    or p.amount <= ZERO
                    or p.payer == p.recipient
                    for p in new
                )
            ):
                raise risk_error("RESERVE_SCENARIO_INVALID")
            seen.update(p.key for p in new)
            deferred = ZERO
            stopped_groups = {groups.get(m, m) for m in window.stops}
            stopped = {m for m in members if groups.get(m, m) in stopped_groups}
            caps: dict[str, Decimal] = {}
            matched: dict[str, Decimal] = {}
            redirected = ZERO
            if index and (experiment or pause_credit):
                if index == 1:
                    trial.initial = {p.key: p.payer for p in overdue}
                caps = trial.installments(overdue, index)
                allowed, matched, redirected = trial.admit(
                    overdue, new, window.start, stopped, window.alternatives or {}
                )
                deferred = _sum(new) - _sum(allowed)
                window = replace(window, contracts=allowed)
                new = allowed
            if not index and stopped and not any(p.payer in stopped for p in original):
                raise risk_error("RESERVE_SCENARIO_INVALID")
            inflow = min(refill, max(ZERO, target - balance)) if index else ZERO
            held = sum(holds.values(), ZERO) if not index else ZERO
            if not ZERO <= held <= balance:
                raise risk_error("RESERVE_INCONSISTENT", 409)
            before = balance + inflow
            if before >= target:
                in_recovery = has_drawn = False
            elif has_drawn and inflow:
                in_recovery = True
            rows = overdue + new
            shock = any(p.payer in stopped for p in rows)
            relapse = bool(index and shock and not periods[-1].shock and in_recovery)
            for p in rows:
                cash.setdefault(p.payer, ZERO)
                cash.setdefault(p.recipient, ZERO)
            opening_cash = sum(cash.values(), ZERO)
            if not index:
                for member, value in holds.items():
                    cash[member] = cash.get(member, ZERO) + value
            # Already delayed contracts miss the first window once. Later only
            # the explicit shock can prevent an old obligation being retried.
            frozen = frozenset(p.key for p in overdue) if not index else frozenset()
            baseline = settle_period(
                rows,
                cash,
                window.start,
                window.end,
                stopped,
                unavailable=frozen,
                installments=caps,
            )
            result = baseline
            # Parked principal creates neither a cash need nor grounds for a grant.
            parked = {p.key: p.amount - caps[p.key] for p in overdue if p.key in caps}
            credits, sources = _support(
                window,
                [replace(p, amount=caps.get(p.key, p.amount)) for p in overdue],
                [
                    replace(p, amount=p.amount - parked.get(p.key, ZERO))
                    for p in baseline.unpaid
                    if p.amount > parked.get(p.key, ZERO)
                ],
                stopped,
                active=active,
                groups=groups,
                rules=rules,
                available_balance=before - held,
                spent=paid_out,
                covered=history,
                scale=scale,
                peak=peak,
            )
            paid = ZERO
            if credits:
                funded = cash.copy()
                for member, value in credits.items():
                    funded[member] += value
                candidate = settle_period(
                    rows,
                    funded,
                    window.start,
                    window.end,
                    stopped,
                    unavailable=frozen,
                    installments=caps,
                )
                if candidate.paid > baseline.paid and len(
                    {p.payer for p in candidate.unpaid}
                ) <= len({p.payer for p in baseline.unpaid}):
                    result = candidate
                    paid = sum(credits.values(), ZERO)
                    for m, value in credits.items():
                        paid_out[m] = paid_out.get(m, ZERO) + value
                    for key, value in sources.items():
                        history[key] = history.get(key, ZERO) + value
            closing = before - held - paid
            has_drawn = has_drawn or bool(paid or held)
            end_cash = sum(result.cash.values(), ZERO)
            old_keys = {p.key for p in overdue}
            old_left = [p for p in result.unpaid if p.key in old_keys]
            prior, due, past, total = _sum(overdue), _sum(new), _sum(old_left), _sum(result.unpaid)
            if (
                prior + due != result.paid + total
                or end_cash + closing != opening_cash + before
                or not ZERO <= paid <= max(ZERO, before - held - rules.protected_floor)
            ):
                raise risk_error("RESERVE_INCONSISTENT", 409)
            cutoff = window.end + timedelta(days=1)
            final = aging(result.unpaid, cutoff, rules.horizon_days)
            streak = {m.member_id: streak.get(m.member_id, 0) + 1 for m in final.members}
            longest = max(longest, max(streak.values(), default=0))
            periods.append(
                DistressPeriod(
                    workout=trial.impact(overdue, new, result.unpaid, caps, matched, redirected)
                    if index and experiment
                    else None,
                    shock=shock,
                    during_recovery=relapse,
                    opening=balance,
                    inflow=inflow,
                    settled_holds=held,
                    paid=paid,
                    closing=closing,
                    opening_cash=opening_cash,
                    closing_cash=end_cash,
                    opening_arrears=prior,
                    deferred=deferred,
                    new_due=due,
                    old_paid=prior - past,
                    new_paid=due - (total - past),
                    old_unpaid=past,
                    new_unpaid=total - past,
                    arrears=total,
                    before_support=_sum(baseline.unpaid),
                    debtors=len(streak),
                    persistent_debtors=len({p.payer for p in old_left}),
                    oldest_days=max((m.oldest_days for m in final.members), default=0),
                )
            )
            cash, overdue, balance = result.cash, result.unpaid, closing
        gap = max(ZERO, target - balance)
        count = str((_units(gap, scale) + step - 1) // step) if step else (None if gap else "0")
        if on_close:
            on_close(result)
        return DistressReport(
            periods,
            final,
            longest,
            any(p.during_recovery for p in periods),
            target,
            gap,
            count,
            refill,
        )


def recurring_distress(
    payments: list[Payment],
    *,
    start: date,
    waves: int,
    freeze: int,
    relapse: int,
    stops: set[str],
    active: set[str],
    groups: dict[str, str],
    rules: ReserveRules,
    target: Decimal,
    balance: Decimal,
    holds: dict[str, Decimal],
    spent: dict[str, Decimal],
    covered: dict[str, Decimal],
    paid_sources: dict[str, Decimal],
    scale: int,
    refill: Decimal,
    peak: PortfolioPeak | None = None,
    pause_credit: bool = False,
    cashless: bool = False,
    workout_periods: int = 0,
    credit_bps: int | None = None,
    counter_demand: bool = False,
) -> DistressReport:
    if (
        not 1 <= freeze <= waves <= 12
        or waves < 2
        or not stops
        or (relapse and not freeze + 2 <= relapse <= waves)
    ):
        raise risk_error("RESERVE_SCENARIO_INVALID")
    length = timedelta(days=rules.horizon_days + 1)
    windows = []
    for i in range(waves):
        rows = (
            payments
            if not i
            else [
                replace(p, key=f"{i}/{p.key}", deadline=p.deadline + length * i)
                for p in payments
                if not p.delayed
            ]
        )
        windows.append(
            Window(
                start + length * i,
                start + length * (i + 1) - timedelta(days=1),
                rows,
                stops if i < freeze or i + 1 == relapse else set(),
            )
        )

    def run(demand: bool) -> DistressReport:
        # Include cohort outcomes in the control even with no other interventions.
        fraction = credit_bps
        if counter_demand and not demand:
            fraction = 0 if pause_credit else credit_bps if credit_bps is not None else 10000
        return project(
            windows,
            active=active,
            groups=groups,
            rules=rules,
            target=target,
            balance=balance,
            holds=holds,
            spent=spent,
            covered=covered,
            paid_sources=paid_sources,
            scale=scale,
            refill=refill,
            peak=peak,
            pause_credit=pause_credit and fraction is None,
            cashless=cashless,
            workout_periods=workout_periods,
            credit_bps=fraction,
            counter_demand=demand,
        )

    report = run(counter_demand)
    if not counter_demand:
        return report
    control = run(False)
    last = control.periods[-1].workout
    if last is None:
        raise risk_error("RESERVE_INCONSISTENT", 409)
    with localcontext(prec=80):
        return replace(
            report,
            control=Control(
                control.final_arrears.total,
                control.final_arrears.over_horizon,
                last.recovered,
                sum((w.deferred for w in control.periods), ZERO),
                sum((w.paid for w in control.periods), ZERO),
            ),
        )
