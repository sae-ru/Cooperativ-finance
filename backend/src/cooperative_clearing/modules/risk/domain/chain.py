"""Prepaid local production, one physical unit per processing stage."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import TYPE_CHECKING, Annotated

from pydantic import Field

from cooperative_clearing.modules.clearing.domain.early_warning import ZERO
from cooperative_clearing.modules.risk.domain.production import Amount, Code, Input, Positive
from cooperative_clearing.modules.risk.domain.types import risk_error

if TYPE_CHECKING:
    from cooperative_clearing.modules.risk.domain.cycle import CycleTerms, Renewal

Party = Annotated[str, Field(min_length=1, max_length=64)]


class Stage(Input):
    member_id: Party
    capacity: Amount
    days: int = Field(strict=True, ge=0, le=84)
    external: Amount
    upstream_price: Positive | None = None


class Chain(Input):
    sources: dict[Code, Annotated[list[Stage], Field(min_length=1, max_length=3)]] = Field(
        default_factory=dict, max_length=24
    )
    wages: dict[Party, Positive] = Field(default_factory=dict, max_length=24)

    def members(self) -> set[str]:
        return set(self.wages) | {s.member_id for path in self.sources.values() for s in path}

    def validate_links(self, terms: "CycleTerms", maker: str, lender: str | None) -> None:
        seen: set[str] = set()
        if (
            maker in self.members()
            or lender in self.members()
            or sum(self.wages.values(), ZERO) > terms.job.extra
            or not self.sources.keys() <= terms.restock.keys()
        ):
            raise risk_error("CHAIN_INVALID")
        for code, path in self.sources.items():
            if not terms.restock[code].price:
                raise risk_error("CHAIN_INVALID")
            for i, s in enumerate(path):
                if s.member_id in seen or (s.upstream_price is not None) != (i + 1 < len(path)):
                    raise risk_error("CHAIN_INVALID")
                seen.add(s.member_id)


@dataclass(frozen=True, slots=True)
class SupplyStep:
    code: str
    initial: bool
    ordered: date
    arrival: date
    payer: str
    member_id: str
    quantity: Decimal
    paid: Decimal
    upstream: Decimal
    external: Decimal
    income: Decimal


@dataclass(frozen=True, slots=True)
class BuyingPower:
    buyer: str
    opening: Decimal
    spent: Decimal
    income: Decimal
    freight_income: Decimal
    legacy_net: Decimal
    closing: Decimal
    shortfall: Decimal


@dataclass(frozen=True, slots=True)
class LocalPeriod:
    steps: list[SupplyStep]
    wages: dict[str, Decimal]
    retained: Decimal
    external: Decimal
    buyers: list[BuyingPower]


@dataclass(frozen=True, slots=True)
class Constraint:
    reason: str
    shortage: Decimal
    resource: str


def allocate(
    terms: "CycleTerms",
    maker: str,
    start: date,
    units: Decimal,
    scale: int,
    renewals: list["Renewal"],
    expenses: Decimal,
) -> LocalPeriod | Constraint | None:
    chain = terms.chain
    if not chain:
        return None
    quantum = Decimal(1).scaleb(-scale)
    wages = {
        k: (units * v).quantize(quantum, rounding=ROUND_FLOOR)
        for k, v in sorted(chain.wages.items())
    }
    steps = []
    for r in renewals:
        path = chain.sources.get(r.code)
        if not path:
            continue
        volume = r.purchased + r.initial_purchase
        rule = terms.restock[r.code]
        lead = sum(s.days for s in path)
        if volume and lead > rule.lead_days:
            return Constraint("stage_lead", Decimal(lead - rule.lead_days), r.code)
        for stage in path:
            if volume > stage.capacity:
                return Constraint("stage_capacity", volume - stage.capacity, r.code)
        # A build and a refill may have different order dates, but share capacity.
        for initial, qty, ordered in (
            (True, r.initial_purchase, start),
            (False, r.purchased, r.ordered),
        ):
            if not qty or ordered is None:
                continue
            due = ordered + timedelta(days=rule.lead_days)
            payer = maker
            gross = (qty * rule.price).quantize(quantum, rounding=ROUND_CEILING)
            for stage in path:
                cost = (qty * stage.external).quantize(quantum, rounding=ROUND_CEILING)
                upstream = (qty * (stage.upstream_price or ZERO)).quantize(
                    quantum, rounding=ROUND_CEILING
                )
                income = gross - cost - upstream
                if income < 0:
                    return Constraint("stage_cost", -income, stage.member_id)
                steps.append(
                    SupplyStep(
                        r.code,
                        initial,
                        ordered,
                        due,
                        payer,
                        stage.member_id,
                        qty,
                        gross,
                        upstream,
                        cost,
                        income,
                    )
                )
                due -= timedelta(days=stage.days)
                payer = stage.member_id
                gross = upstream
    retained = sum(wages.values(), ZERO) + sum((s.income for s in steps), ZERO)
    if retained > expenses:
        raise risk_error("CYCLE_BALANCE", 409)
    return LocalPeriod(steps, wages, retained, expenses - retained, [])
