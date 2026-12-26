"""Read-only settlement paths. A confirmed hold is discharged once in wave one."""

from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.adaptive_reserve import (
    ReserveAdjustment,
    assess_reserve,
    reserve_target,
)
from cooperative_clearing.modules.risk.domain.reserve import (
    ZERO,
    ReserveRules,
    ReserveTrial,
    _units,
)
from cooperative_clearing.modules.risk.domain.types import exact_amount, risk_error


@dataclass(frozen=True)
class ReserveWave:
    opening: Decimal
    inflow: Decimal
    settled_holds: Decimal
    paid: Decimal
    extra: Decimal
    closing: Decimal
    direct: Decimal
    secondary_before: Decimal
    secondary_after: Decimal
    member_cap: Decimal
    group_cap: Decimal


@dataclass(frozen=True)
class ReserveSequence:
    waves: list[ReserveWave]
    refill: Decimal
    restoration_target: Decimal
    restoration_gap: Decimal
    periods_to_restore: str | None


def settle_wave(
    trial: ReserveTrial,
    adjustment: ReserveAdjustment | None,
    *,
    rules: ReserveRules,
    groups: dict[str, str],
    balance: Decimal,
    held: Decimal,
    inflow: Decimal,
    spent: dict[str, Decimal],
) -> tuple[ReserveWave, dict[str, Decimal]]:
    """Apply the same improvement gate as a live proposal, without writing a journal."""
    with localcontext(prec=80):
        pay = trial.secondary_after < trial.secondary_before
        paid = trial.allocated if pay else ZERO
        member_cap = adjustment.member_cap if adjustment else rules.member_cap
        group_cap = adjustment.group_cap if adjustment else rules.group_cap
        closing = balance + inflow - held - paid
        used = spent.copy()
        if pay:
            for grant in trial.grants:
                used[grant.member_id] = used.get(grant.member_id, ZERO) + grant.amount
            group_used: dict[str, Decimal] = defaultdict(Decimal)
            for m, amount in used.items():
                group_used[groups.get(m, m)] += amount
            if any(
                grant.amount
                and (used[grant.member_id] > member_cap or group_used[grant.group_id] > group_cap)
                for grant in trial.grants
            ):
                raise risk_error("RESERVE_INCONSISTENT", 409)
        if (
            not ZERO <= held <= balance
            or inflow < 0
            or paid > max(ZERO, balance + inflow - held - rules.protected_floor)
            or sum(used.values(), ZERO) - sum(spent.values(), ZERO) != paid
        ):
            raise risk_error("RESERVE_INCONSISTENT", 409)
        return ReserveWave(
            balance,
            inflow,
            held,
            paid,
            adjustment.extra_allocation if pay and adjustment else ZERO,
            closing,
            trial.direct,
            trial.secondary_before,
            trial.secondary_after if pay else trial.secondary_before,
            member_cap,
            group_cap,
        ), used


def repeat_shock(
    payments: list[Payment],
    trial: ReserveTrial,
    adjustment: ReserveAdjustment | None,
    *,
    count: int,
    refill: Decimal,
    rules: ReserveRules,
    active: set[str],
    groups: dict[str, str],
    balance: Decimal,
    held: Decimal,
    spent: dict[str, Decimal],
    scale: int,
) -> ReserveSequence:
    """Recur on new contracts of the same shape. No claim or cash is rolled back."""
    with localcontext(prec=80):
        if not 2 <= count <= 12 or not trial.stopped:
            raise risk_error("RESERVE_SCENARIO_INVALID")
        exact_amount(refill, allow_zero=True)
        step = _units(refill, scale)
        peak = adjustment.peak if adjustment else None
        target = reserve_target(rules, ZERO, ZERO, peak)[1]
        first, usage = settle_wave(
            trial,
            adjustment,
            rules=rules,
            groups=groups,
            balance=balance,
            held=held,
            inflow=ZERO,
            spent=spent,
        )
        waves = [first]
        for index in range(1, count):
            previous = waves[-1].closing
            inflow = min(refill, max(ZERO, target - previous))
            renewed = [replace(p, key=f"{index}/{p.key}", delayed=False) for p in payments]
            result, limits = assess_reserve(
                renewed,
                active=active,
                groups=groups,
                stops=set(trial.stopped) & active,
                rules=rules,
                balance=previous + inflow,
                held=ZERO,
                spent=usage,
                covered={},
                scale=scale,
                peak=peak,
            )
            wave, usage = settle_wave(
                result,
                limits,
                rules=rules,
                groups=groups,
                balance=previous,
                held=ZERO,
                inflow=inflow,
                spent=usage,
            )
            waves.append(wave)
        gap = max(ZERO, target - waves[-1].closing)
        periods = str((_units(gap, scale) + step - 1) // step) if step else (None if gap else "0")
        return ReserveSequence(waves, refill, target, gap, periods)
