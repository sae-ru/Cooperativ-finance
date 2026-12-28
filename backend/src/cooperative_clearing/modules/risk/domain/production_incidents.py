"""Equipment outages, advance assignments and producer-funded emergency slots."""

from dataclasses import dataclass, fields, replace
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cooperative_clearing.modules.risk.domain.backup_economics import BackupPolicy
from cooperative_clearing.modules.risk.domain.booking_accounts import EconomicMonth


class EquipmentLimit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    start: int = Field(ge=1, le=120)
    months: int = Field(ge=1, le=120)
    first_line: int = Field(1, ge=1, le=12)
    lines: int = Field(12, ge=1, le=12)
    remaining: int = Field(0, ge=0, le=3)

    @model_validator(mode="after")
    def check_range(self) -> Self:
        if self.first_line + self.lines - 1 > 12:
            raise ValueError("Equipment event exceeds the line range")
        return self


class ContingencyPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    economics: BackupPolicy | None = Field(None, exclude_if=lambda v: v is None)
    anticipate: bool = True
    remember: bool = True
    rush_budget: int = Field(1, ge=0, le=1_000_000)
    incidents: tuple[EquipmentLimit, ...] | None = Field(
        None, min_length=1, max_length=12, strict=False, exclude_if=lambda v: v is None
    )
    warnings: tuple[EquipmentLimit, ...] | None = Field(
        None, min_length=1, max_length=12, strict=False, exclude_if=lambda v: v is None
    )

    def limits(self, month: int, *, warning: bool = False) -> list[int]:
        """Overlapping causes restrict the same installed equipment only once."""
        limits = [3] * 12
        for event in (self.warnings if warning else self.incidents) or ():
            if event.start <= month < event.start + event.months:
                offset = event.first_line - 1
                for i in range(offset, offset + event.lines):
                    limits[i] = min(limits[i], event.remaining)
        if self.economics and self.economics.groups:
            for group, remaining in self.economics.outages(month, warning).items():
                for line in self.economics.groups[group - 1].lines:
                    limits[line - 1] = min(limits[line - 1], remaining)
        return limits


AssignmentStatus = Literal[
    "PLANNED", "NOT_NEEDED", "EQUIPMENT", "LOCAL", "STOCK", "MAKER", "BUYER", "DELIVERED"
]


@dataclass(frozen=True)
class BackupOrder:
    buyer: int
    maker: int
    planned: int
    delivered: int = 0
    status: AssignmentStatus = "PLANNED"


def backup_market(
    prediction: list[int],
    booked: list[int],
    expected: list[int],
    quota: int,
    urgent: list[int],
) -> tuple[list[tuple[bool, int, int]], list[tuple[int, int]]]:
    count = len(expected)
    slots = [
        (i, n)
        for n in range(quota)
        for i in range(count)
        if expected[i] == 3 and n < 3 - max(booked[i], prediction[i])
    ]
    # Consider urgent claims first. Augmenting a match can move an earlier
    # claim to another supplier, but can never discard it.
    needs = sorted(
        (n >= urgent[i], n, i) for i in range(count) for n in range(expected[i], prediction[i])
    )
    return needs, slots


def assign_backups(
    prediction: list[int],
    booked: list[int],
    expected: list[int],
    neighbors: int,
    quota: int,
    urgent: list[int],
) -> list[BackupOrder]:
    """Match forecast lots to distinct compatible slots. Public line numbers start at 1."""
    needs, slots = backup_market(prediction, booked, expected, quota, urgent)
    return [
        BackupOrder(needs[r][2] + 1, slots[k][0] + 1, 1)
        for r, k in volume_match(needs, slots, neighbors, len(expected))
    ]


def volume_match(
    needs: list[tuple[bool, int, int]], slots: list[tuple[int, int]], neighbors: int, count: int
) -> list[tuple[int, int]]:
    """Stage 31 matching, retaining both indices for independent economic appraisal."""
    matched: dict[int, int] = {}

    def assign(claim: int, visited: set[int]) -> bool:
        buyer = needs[claim][2]
        for slot, (maker, _) in enumerate(slots):
            if slot in visited or not 1 <= (maker - buyer) % count <= neighbors:
                continue
            visited.add(slot)
            if slot not in matched or assign(matched[slot], visited):
                matched[slot] = claim
                return True
        return False

    for claim in range(len(needs)):
        assign(claim, set())
    # Keep individual lots in priority order even when the same pair occurs twice.
    return sorted((claim, slot) for slot, claim in matched.items())


@dataclass(frozen=True)
class Emergency:
    installed: int = 0
    broken: int = 0
    physical_denied: int = 0
    unfunded: int = 0
    granted: int = 0
    cash_draw: int = 0
    paid: Decimal = Decimal(0)
    credit: Decimal = Decimal(0)
    standby: int = 0
    standby_lost: int = 0
    standby_cost: Decimal = Decimal(0)
    made: int = 0
    received: int = 0


def aggregate(rows: list[Emergency], *, successive: bool = False) -> Emergency:
    result = Emergency(**{f.name: sum(getattr(r, f.name) for r in rows) for f in fields(Emergency)})
    return replace(result, credit=rows[-1].credit) if successive else result


@dataclass(frozen=True)
class IncidentMonth:
    routes: list[BackupOrder]
    lines: list[Emergency]
    totals: Emergency
    economics: Annotated[EconomicMonth | None, Field(exclude_if=lambda v: v is None)] = None


def finance(
    *,
    installed: int,
    booked: int,
    flexible: int,
    orders: int,
    available_cash: int,
    working_cost: int,
    budget: int,
    rate: Decimal,
    credit: Decimal,
    external: bool = False,
    change: Decimal = Decimal(0),
    advance_units: int = 1,
) -> Emergency:
    """Fund whole slots before sales. Fractional prepaid balances stay with the payer."""
    surviving = min(booked, installed)
    need = max(0, orders - surviving)
    possible = min(need, flexible, installed - surviving)
    granted = possible
    # No payment, salary or supplier margin from today's orders can pay this invoice.
    if not external and rate:
        while granted:
            charge = rate * granted
            free = max(0, available_cash - working_cost * (surviving + granted))
            if charge <= budget and charge <= free + credit + change:
                break
            granted -= 1
    paid = Decimal(0) if external else rate * granted
    used = min(change, max(Decimal(0), paid - credit))
    draw = max(0, int((paid - credit - used).to_integral_value(rounding="ROUND_CEILING")))
    if draw:
        # A larger advance is optional and cannot touch working capital.
        free = max(0, available_cash - working_cost * (surviving + granted))
        draw = min(free, max(advance_units, draw))
    balance = credit + draw + used - paid
    if not 0 <= balance < advance_units or draw > max(0, available_cash):
        raise AssertionError("unfunded rush invoice")
    return Emergency(
        installed=installed,
        broken=booked - surviving,
        physical_denied=need - possible,
        unfunded=possible - granted,
        granted=granted,
        cash_draw=draw,
        paid=paid,
        credit=balance,
    )
