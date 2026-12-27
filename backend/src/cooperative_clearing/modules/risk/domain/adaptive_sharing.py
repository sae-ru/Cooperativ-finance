"""Causal limits on the allocation of realised margins, in whole currency ticks."""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field


class BenefitPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    window: int = Field(6, strict=True, ge=1, le=12)
    insurance_bps: int = Field(2500, strict=True, ge=0, le=10000)
    priority_bps: int = Field(5000, strict=True, ge=0, le=10000)


@dataclass(frozen=True)
class Conditions:
    orders: int
    buy_gap: int = 0
    finance_gap: int = 0
    postponed: int = 0
    fund_gap: int = 0
    premium_room: int = 0
    cap_bps: int = 0


@dataclass(frozen=True)
class BenefitDecision[N]:
    target: N
    rate_bps: int
    postponed: int
    fund_gap: N
    premium_room: N
    insurance: N
    buyer_support: N
    maker_support: N


def limits(
    policy: BenefitPolicy,
    env: Conditions,
    *,
    price: int,
    ceiling: int,
    max_rate: int,
    opening: int,
    previous_target: int,
    recent_paid: Sequence[int],
    need: int,
    eligible: int,
) -> tuple[int, int]:
    """Raise cover promptly, but release at most one lot of target per quiet month."""
    if (
        env.orders <= 0
        or not 0 <= env.cap_bps <= 10000
        or min(env.buy_gap, env.finance_gap, env.postponed, env.fund_gap, env.premium_room) < 0
    ):
        raise ValueError("invalid decision inputs")
    past = recent_paid[1 - policy.window :] if policy.window > 1 else ()
    # Use actual past disbursements. Repeated observations of an unpaid
    # shortfall must not turn it into multiple independent liabilities.
    pressure = min(env.orders, max(env.buy_gap + env.postponed, env.finance_gap))
    exposure = (ceiling * pressure + env.orders - 1) // env.orders
    target = min(ceiling, max(need + sum(past), exposure, previous_target - price))
    squeeze = min(env.orders, env.finance_gap)
    normal = max_rate * (2 * env.orders - squeeze) // (2 * env.orders)
    gap = max(0, need + target - opening)
    required = (gap * 10000 + eligible - 1) // eligible if eligible else 0
    return target, min(max_rate, max(normal, required))


def premium_capacity(base: int, current: int, charge: int, cap_bps: int) -> int:
    """Maximum part of this charge that may count as an insurance premium.

    current + x <= (base - charge + x) * cap_bps / 10000.
    The charge includes x, so the insurance part must not be subtracted twice.
    """
    if not charge or base < charge + current or not cap_bps:
        return 0
    if cap_bps == 10000:
        return charge
    return min(charge, max(0, ((base - charge) * cap_bps - current * 10000) // (10000 - cap_bps)))
