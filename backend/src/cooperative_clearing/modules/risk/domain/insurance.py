"""A separate last layer, computed only on final residual losses."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cooperative_clearing.modules.risk.domain.reserve import ZERO, _split
from cooperative_clearing.modules.risk.domain.types import exact_amount, risk_error

Money = Annotated[Decimal, Field(ge=0, max_digits=38, decimal_places=12)]


class InsuranceRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    target: Money
    floor: Money
    deductible: Money
    share_bps: int = Field(strict=True, ge=1, le=10_000)
    claim_limit: Money
    group_limit: Money
    # Omit the optional field from legacy journal payloads and retry fingerprints.
    cap_bps: int | None = Field(None, strict=True, ge=0, le=10_000, exclude_if=lambda v: v is None)
    reserve_bps: int | None = Field(
        None, strict=True, ge=0, le=10_000, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.floor >= self.target or not 0 < self.claim_limit <= self.group_limit:
            raise ValueError("Invalid floor or indemnity limits")
        return self

    def validate_unit(self, scale: int) -> None:
        for n in (self.target, self.floor, self.deductible, self.claim_limit, self.group_limit):
            units(n, scale)


@dataclass(frozen=True, slots=True)
class Claim:
    risk: str
    group: str
    residual: Decimal
    covered: Decimal = ZERO

    def entitlement(self, rules: InsuranceRules, scale: int) -> Decimal:
        """Cumulative limit. Round down once, before deducting previously paid amounts."""
        with localcontext(prec=80):
            base = max(ZERO, exact_amount(self.residual, allow_zero=True) - rules.deductible)
            value = min(rules.claim_limit, base * rules.share_bps / 10_000)
            return Decimal(int(value.scaleb(scale))).scaleb(-scale)


def units(amount: Decimal, scale: int) -> int:
    with localcontext(prec=80):
        value = exact_amount(amount, allow_zero=True).scaleb(scale)
        if not 0 <= scale <= 12 or value != value.to_integral_value():
            raise risk_error("INSURANCE_INVALID")
        return int(value)


def claim_limits(
    rules: InsuranceRules, claims: Iterable[Claim], spent: Mapping[str, Decimal], scale: int
) -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    """Unpaid rights before rationing by cash, in indivisible steps."""
    with localcontext(prec=80):
        seen: set[str] = set()
        groups: dict[str, dict[str, int]] = defaultdict(dict)
        for claim in claims:
            if (
                not claim.risk
                or not claim.group
                or claim.risk in seen
                or claim.covered > claim.residual
            ):
                raise risk_error("INSURANCE_INVALID")
            seen.add(claim.risk)
            groups[claim.group][claim.risk] = max(
                0, units(claim.entitlement(rules, scale), scale) - units(claim.covered, scale)
            )
        cap = units(rules.group_limit, scale)
        limits = {
            key: min(sum(entries.values()), max(0, cap - units(spent.get(key, ZERO), scale)))
            for key, entries in groups.items()
        }
        return groups, limits


def allocate(
    rules: InsuranceRules,
    claims: Iterable[Claim],
    spent: Mapping[str, Decimal],
    free_balance: Decimal,
    scale: int,
) -> dict[str, Decimal]:
    """Group identical beneficiaries first. Prior spend includes holds and settled claims."""
    with localcontext(prec=80):
        rules.validate_unit(scale)
        budget = max(0, units(free_balance, scale) - units(rules.floor, scale))
        groups, limits = claim_limits(rules, claims, spent, scale)
        return {
            key: Decimal(value).scaleb(-scale)
            for group, amount in _split(limits, budget).items()
            for key, value in _split(groups[group], amount).items()
        }


def missing_collateral(movements: Iterable[Decimal]) -> Decimal:
    """Signed journal order. A deposit before a debit is never a future replenishment."""
    with localcontext(prec=80):
        gap = ZERO
        for movement in movements:
            gap = max(ZERO, gap - movement)
        return gap
