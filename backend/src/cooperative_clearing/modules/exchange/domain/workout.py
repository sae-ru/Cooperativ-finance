"""Fixed maturity, cumulative minimums and exact redistribution after real payments."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext

from cooperative_clearing.modules.exchange.domain.types import exchange_error


@dataclass(frozen=True, slots=True)
class Installment:
    due: date
    amount: Decimal


@dataclass(frozen=True, slots=True)
class Progress:
    status: str
    paid: Decimal
    due_now: Decimal
    future: list[Installment]


def cumulative(total: int, elapsed: int, periods: int) -> int:
    """Minimum at a cutoff, in indivisible ticks. Last cutoff always calls the balance."""
    return (total * min(periods, elapsed) + periods - 1) // periods


def payment_targets(total: int, left: int, elapsed: int, periods: int) -> tuple[int, list[int]]:
    """Exclude prepaid dates, catch up arrears, then redistribute over unfilled slots."""
    paid = total - left
    elapsed = min(periods, elapsed)
    catch_up = max(0, cumulative(total, elapsed, periods) - paid)
    covered = max(elapsed, paid * periods // total)
    slots = periods - covered
    targets = [0] * (covered - elapsed)
    previous = 0
    for k in range(1, slots + 1):
        target = cumulative(left - catch_up, k, slots)
        targets.append(target - previous)
        previous = target
    return catch_up, targets


def schedule(
    principal: Decimal,
    remaining: Decimal,
    scale: int,
    start: date,
    periods: int,
    interval_days: int,
    today: date,
) -> Progress:
    with localcontext(prec=80):
        if (
            not 0 <= scale <= 12
            or not 2 <= periods <= 12
            or not 1 <= interval_days <= 90
            or not principal.is_finite()
            or not remaining.is_finite()
            or not 0 <= remaining <= principal
        ):
            raise exchange_error("WORKOUT_INVALID")
        total = int(principal.scaleb(scale))
        left = int(remaining.scaleb(scale))
        if total < periods or total != principal.scaleb(scale) or left != remaining.scaleb(scale):
            raise exchange_error("WORKOUT_INVALID")
        # A payment is timely through the whole UTC day shown in the agreement.
        elapsed = min(periods, max(0, (today - start).days - 1) // interval_days)
        paid = total - left
        catch_up, targets = payment_targets(total, left, elapsed, periods)
        future = [
            Installment(
                start + timedelta(days=(elapsed + k) * interval_days),
                Decimal(amount).scaleb(-scale),
            )
            for k, amount in enumerate(targets, 1)
            if amount
        ]
        status = (
            "COMPLETED"
            if not left
            else "MISSED"
            if catch_up
            else "ON_TRACK"
            if paid >= cumulative(total, 1, periods)
            else "WAITING"
        )
        return Progress(status, principal - remaining, Decimal(catch_up).scaleb(-scale), future)
