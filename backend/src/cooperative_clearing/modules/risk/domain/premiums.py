"""One prospective group loss, protected budgets and voluntary funding advice."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Literal

from cooperative_clearing.modules.risk.domain.cash_forecast import FundingForecast
from cooperative_clearing.modules.risk.domain.insurance import (
    Claim,
    InsuranceRules,
    claim_limits,
    units,
)
from cooperative_clearing.modules.risk.domain.reserve import ZERO, _split
from cooperative_clearing.modules.risk.domain.types import risk_error


@dataclass(frozen=True, slots=True)
class Contributor:
    member_id: str
    group: str
    spare: Decimal
    exposure: Decimal = ZERO
    impact: Decimal = ZERO
    committed: Decimal = ZERO
    blocked: str | None = None


@dataclass(frozen=True, slots=True)
class PremiumLine:
    member_id: str
    weight: Decimal
    spare: Decimal
    committed: Decimal
    capacity: Decimal
    amount: Decimal
    blocked: str | None


FundingState = Literal["CEILING", "SHORT", "REVIEW", "LIMITED", "SUFFICIENT"]


@dataclass(frozen=True, slots=True)
class FundingPlan:
    state: FundingState
    outstanding: Decimal
    shock: Decimal
    required: Decimal
    shortfall: Decimal
    above_target: Decimal
    pending: Decimal
    proposed: Decimal
    unfunded: Decimal
    exhausted_groups: int
    cap_bps: int
    members: list[PremiumLine]
    forecast: FundingForecast | None = None


def capped_split(weights: dict[str, int], caps: dict[str, int], goal: int) -> dict[str, int]:
    """Water filling with integer remainders. Each binding cap is removed once."""
    if (
        weights.keys() != caps.keys()
        or goal < 0
        or any(v <= 0 for v in weights.values())
        or any(v < 0 for v in caps.values())
    ):
        raise risk_error("INSURANCE_INVALID")
    left = min(goal, sum(caps.values()))
    total = sum(weights.values())
    remaining = weights.copy()
    result = {}
    for k in sorted(weights, key=lambda m: Fraction(caps[m], weights[m])):
        if caps[k] * total > left * weights[k]:
            break
        result[k] = caps[k]
        left -= caps[k]
        total -= remaining.pop(k)
    # _split expects claims at least as large as its budget. A common multiplier
    # preserves proportions even when each weight is a small relative score.
    result.update(_split({k: v * left for k, v in remaining.items()}, left))
    return result


@dataclass(frozen=True, slots=True)
class FundingNeed:
    outstanding: Decimal
    shock: Decimal
    required: Decimal
    exhausted_groups: int


def funding_need(
    rules: InsuranceRules,
    scale: int,
    held: Decimal,
    groups: Iterable[str],
    claims: Iterable[Claim],
    spent: Mapping[str, Decimal],
) -> FundingNeed:
    """Only remaining rights can be hit by the next full group shock."""
    with localcontext(prec=80):
        limit = units(rules.claim_limit, scale)
        group_limit = units(rules.group_limit, scale)
        _, due = claim_limits(rules, claims, spent, scale)
        outstanding = sum(due.values())
        shock = exhausted = 0
        for key, count in Counter(groups).items():
            capacity = group_limit - units(spent.get(key, ZERO), scale) - due.get(key, 0)
            exhausted += int(capacity <= 0)
            shock = max(shock, min(capacity, count * limit))
        required = units(rules.floor, scale) + units(held, scale) + outstanding + shock
        return FundingNeed(
            Decimal(outstanding).scaleb(-scale),
            Decimal(shock).scaleb(-scale),
            Decimal(required).scaleb(-scale),
            exhausted,
        )


def assess_funding(
    rules: InsuranceRules,
    scale: int,
    balance: Decimal,
    held: Decimal,
    contributors: Iterable[Contributor],
    claims: Iterable[Claim],
    spent: Mapping[str, Decimal],
    *,
    pending: Decimal = ZERO,
    cap_bps: int | None = None,
    collection_limit: Decimal | None = None,
    deferred: int = 0,
) -> FundingPlan:
    """Stress the largest remaining group after covering all existing admissible claims."""
    with localcontext(prec=80):
        rules.validate_unit(scale)
        if cap_bps is None:
            cap_bps = rules.cap_bps if rules.cap_bps is not None else 2500
        cash, reserved = units(balance, scale), units(held, scale)
        ceiling, queued = units(rules.target, scale), units(pending, scale)
        if reserved > cash or type(cap_bps) is not int or not 0 <= cap_bps <= 10_000:
            raise risk_error("INSURANCE_INVALID")
        members = sorted(contributors, key=lambda m: m.member_id)
        limit = units(rules.claim_limit, scale)
        need = funding_need(rules, scale, held, (m.group for m in members), claims, spent)
        required = int(need.required.scaleb(scale))
        gap = max(0, required - cash)
        goal = max(0, min(required, ceiling) - cash - queued)
        if collection_limit is not None:
            goal = min(goal, units(collection_limit, scale))
        weights = {}
        caps = {}
        for member in members:
            key = member.member_id
            if not key or not member.group or key in weights:
                raise risk_error("INSURANCE_INVALID")
            weights[key] = (
                limit
                + min(limit, units(member.exposure, scale))
                + min(limit, units(member.impact, scale))
            )
            cap = units(member.spare, scale) * cap_bps // 10_000
            available = max(0, cap - units(member.committed, scale))
            caps[key] = 0 if member.blocked else available
        suggested = capped_split(weights, caps, goal)

        def amount(n: int) -> Decimal:
            return Decimal(n).scaleb(-scale)

        proposed = sum(suggested.values())
        state: FundingState
        if required > ceiling:
            state = "CEILING"
        elif gap:
            state = "SHORT"
        elif deferred:
            state = "REVIEW"
        elif need.exhausted_groups:
            state = "LIMITED"
        else:
            state = "SUFFICIENT"
        return FundingPlan(
            state,
            need.outstanding,
            need.shock,
            need.required,
            amount(gap),
            amount(max(0, required - ceiling)),
            pending,
            amount(proposed),
            amount(gap - proposed),
            need.exhausted_groups,
            cap_bps,
            [
                PremiumLine(
                    m.member_id,
                    amount(weights[m.member_id]),
                    m.spare,
                    m.committed,
                    amount(caps[m.member_id]),
                    amount(suggested[m.member_id]),
                    m.blocked,
                )
                for m in members
            ],
        )
