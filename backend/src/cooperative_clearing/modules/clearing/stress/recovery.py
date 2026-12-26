"""Paired, out-of-sample reserve trials across disjoint settlement periods."""

from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from typing import TypedDict

from cooperative_clearing.modules.clearing.stress.market import Offer
from cooperative_clearing.modules.clearing.stress.reserve import Portfolio, portfolio
from cooperative_clearing.modules.risk.domain.adaptive_reserve import (
    PortfolioPeak,
    assess_reserve,
    portfolio_peak,
)
from cooperative_clearing.modules.risk.domain.reserve import ZERO, AdaptiveRules, ReserveRules
from cooperative_clearing.modules.risk.domain.reserve_sequence import settle_wave

# Only the synthetic experiment supplies these numbers.
FIXED = ReserveRules(Decimal(75), Decimal(15), Decimal(30), Decimal(45), 21)
ADAPTIVE = replace(FIXED, adaptive=AdaptiveRules(2, Decimal(225), Decimal(85), Decimal(110)))
REFILL = 10


@dataclass(frozen=True)
class Period:
    week: int
    data: Portfolio
    peak: PortfolioPeak

    @classmethod
    def build(cls, tape: list[list[Offer]], week: int) -> "Period":
        data = portfolio(tape, week)
        return cls(week, data, portfolio_peak(data.book, data.active, data.groups, data.opening))


class Stage(TypedDict):
    week: int
    stopped: list[str]
    opening: int
    inflow: int
    direct: int
    without: int
    after: int
    paid: int
    extra: int
    closing: int
    target: int
    member_cap: int
    group_cap: int
    cap_shortfall: int
    budget_shortfall: int


@dataclass(frozen=True)
class Path:
    stages: list[Stage]
    restoration_target: int
    restoration_gap: int

    @property
    def secondary(self) -> int:
        return sum(r["after"] for r in self.stages)

    def recovery_periods(self, per_period: int) -> int | None:
        if per_period < 0:
            raise ValueError("Negative deposit rate")
        if not self.restoration_gap:
            return 0
        if not per_period:
            return None
        return (self.restoration_gap + per_period - 1) // per_period

    def details(self) -> dict[str, object]:
        # Only after the final shock: hold the target constant and record
        # the last (possibly partial) deposit. A zero rate gives no recovery.
        cash = self.stages[-1]["closing"]
        recovery = []
        while cash < self.restoration_target:
            credit = min(REFILL, self.restoration_target - cash)
            cash += credit
            recovery.append({"inflow": credit, "closing": cash})
        return {
            "recovery": recovery,
            "stages": self.stages,
            "secondary": self.secondary,
            "restoration_target": self.restoration_target,
            "restoration_gap": self.restoration_gap,
            "periods_at_zero": self.recovery_periods(0),
            "periods_at_refill": self.recovery_periods(REFILL),
        }


def _target(period: Period, rules: ReserveRules) -> int:
    # Size before the new shock. There are no unpaid holds in this experiment.
    data = period.data
    _, assessment = assess_reserve(
        data.book,
        active=data.active,
        groups=data.groups,
        stops=set(),
        rules=rules,
        balance=ZERO,
        held=ZERO,
        spent={},
        covered={},
        scale=0,
        opening=data.opening,
        peak=period.peak,
    )
    return int(assessment.effective_target if assessment else rules.target)


def replay(
    periods: list[Period],
    shocks: list[tuple[str, ...]],
    rules: ReserveRules,
    initial: int,
    targets: list[int],
    *,
    refill: int = 0,
) -> Path:
    """Carry the actual pool and cumulative cap use. No contract is settled twice."""
    with localcontext(prec=80):
        balance = initial
        spent: dict[str, Decimal] = {}
        stages: list[Stage] = []
        keys: set[str] = set()
        if not periods or refill < 0 or initial < rules.protected_floor:
            raise ValueError("Invalid reserve path")
        for period, stopped, target in zip(periods, shocks, targets, strict=True):
            data = period.data
            if keys.intersection(p.key for p in data.book):
                raise ValueError("Repeated obligation in a new crisis")
            keys.update(p.key for p in data.book)
            inflow = min(refill, max(0, target - balance)) if stages else 0
            opening = balance
            balance += inflow
            result, adjustment = assess_reserve(
                data.book,
                active=data.active,
                groups=data.groups,
                rules=rules,
                balance=Decimal(balance),
                held=ZERO,
                spent=spent,
                covered={},
                scale=0,
                opening=data.opening,
                stops=set(stopped),
                peak=period.peak,
            )
            wave, spent = settle_wave(
                result,
                adjustment,
                rules=rules,
                groups=data.groups,
                balance=Decimal(opening),
                held=ZERO,
                inflow=Decimal(inflow),
                spent=spent,
            )
            balance = int(wave.closing)
            if balance < rules.protected_floor or initial + sum(
                r["inflow"] for r in stages
            ) + inflow != balance + sum(spent.values(), ZERO):
                raise ArithmeticError("Reserve drift")
            stages.append(
                {
                    "week": period.week,
                    "stopped": result.stopped,
                    "opening": opening,
                    "inflow": inflow,
                    "direct": int(result.direct),
                    "without": int(result.secondary_before),
                    "after": int(wave.secondary_after),
                    "paid": int(wave.paid),
                    "extra": int(wave.extra),
                    "closing": balance,
                    "target": target,
                    "member_cap": int(wave.member_cap),
                    "group_cap": int(wave.group_cap),
                    "cap_shortfall": int(result.cap_shortfall),
                    "budget_shortfall": int(result.budget_shortfall),
                }
            )
        return Path(stages, targets[-1], max(0, targets[-1] - balance))


def _summary(paths: list[Path], control: list[Path]) -> dict[str, object]:
    return {
        "affected_paths": sum(p.secondary > 0 for p in paths),
        "spreading_by_wave": [sum(p.stages[i]["after"] > 0 for p in paths) for i in range(3)],
        "max_secondary": max(p.secondary for p in paths),
        "sum_secondary": sum(p.secondary for p in paths),
        "min_balance": min(r["closing"] for p in paths for r in p.stages),
        "exhausted": sum(
            any(r["closing"] == FIXED.protected_floor for r in p.stages) for p in paths
        ),
        "hit_before_recovery": sum(
            any(
                earlier["paid"] and later["opening"] + later["inflow"] < earlier["target"]
                for earlier, later in zip(p.stages[:-1], p.stages[1:], strict=True)
            )
            for p in paths
        ),
        "unrestored": sum(p.restoration_gap > 0 for p in paths),
        "max_recovery_periods": max(p.recovery_periods(REFILL) or 0 for p in paths),
        "improved": sum(p.secondary < c.secondary for p, c in zip(paths, control, strict=True)),
        "worse": sum(p.secondary > c.secondary for p, c in zip(paths, control, strict=True)),
    }


def compare_recovery(tape: list[list[Offer]]) -> dict[str, object]:
    # Week 1 is the sizing sample. No subsequent order is visible at funding.
    training = Period.build(tape, 1)
    initial = _target(training, ADAPTIVE)
    periods = [Period.build(tape, week) for week in (5, 9, 13)]
    targets = [_target(p, ADAPTIVE) for p in periods]
    modes = {
        "fixed": (FIXED, int(FIXED.target), [int(FIXED.target)] * 3, 0),
        "caps_only": (ADAPTIVE, int(FIXED.target), [int(FIXED.target)] * 3, 0),
        "size_only": (replace(FIXED, target=Decimal(initial)), initial, targets, 0),
        "adaptive": (ADAPTIVE, initial, targets, 0),
        "with_inflows": (ADAPTIVE, initial, targets, REFILL),
    }

    def run(shocks: list[tuple[str, ...]]) -> dict[str, Path]:
        paths = {
            label: replay(periods, shocks, rule, cash, goals, refill=rate)
            for label, (rule, cash, goals, rate) in modes.items()
        }
        controls = paths["fixed"].stages
        if any(
            (a["stopped"], a["direct"], a["without"]) != (b["stopped"], b["direct"], b["without"])
            for path in paths.values()
            for a, b in zip(path.stages, controls, strict=True)
        ):
            raise ArithmeticError("Unmatched reserve experiment")
        return paths

    # Repeated failures of every pair connected in the training book. A separate
    # adverse path selects the highest funded gap in each current calendar.
    cases = [run([pair] * 3) for pair in training.data.pairs]
    fixed = [c["fixed"] for c in cases]
    worst = max(cases, key=lambda c: c["adaptive"].secondary)
    adverse = run([tuple(p.peak.groups) for p in periods])
    return {
        "model": "reserve-recovery-v1",
        "waves": 3,
        "cases": len(cases),
        "refill": REFILL,
        "minimum": int(FIXED.target),
        "floor": int(FIXED.protected_floor),
        "member_cap": int(FIXED.member_cap),
        "group_cap": int(FIXED.group_cap),
        "ceilings": {
            k: int(v) for k, v in vars(ADAPTIVE.adaptive).items() if k.endswith("_ceiling")
        }
        if ADAPTIVE.adaptive
        else {},
        "training_peak": int(training.peak.amount),
        "initial_target": initial,
        "future_waves": ADAPTIVE.adaptive.future_waves if ADAPTIVE.adaptive else 0,
        "target_by_wave": targets,
        "without_fund": sum(sum(r["without"] for r in p.stages) > 0 for p in fixed),
        "summary": {label: _summary([c[label] for c in cases], fixed) for label in modes},
        "worst": {label: path.details() for label, path in worst.items()},
        "adverse": {label: path.details() for label, path in adverse.items()},
    }
