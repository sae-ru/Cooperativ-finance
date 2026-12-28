"""Limits on unbooked machinery and decision evidence known at a monthly cutoff."""

from dataclasses import dataclass, fields
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cooperative_clearing.modules.risk.domain.production_incidents import ContingencyPolicy


class CapacityOutage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    start: int = Field(ge=1, le=120)
    months: int = Field(ge=1, le=120)
    first_line: int = Field(1, ge=1, le=12)
    lines: int = Field(12, ge=1, le=12)
    available: int = Field(0, ge=0, le=3)


class StabilityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    contingency: ContingencyPolicy | None = Field(None, exclude_if=lambda v: v is None)
    min_wins: int = Field(2, ge=1, le=24)
    hold_months: int = Field(3, ge=0, le=24)
    window_only: bool = False
    prior_slots: int = Field(4, ge=0, le=72)
    rush_limit: int = Field(3, ge=0, le=3)
    outages: tuple[CapacityOutage, ...] | None = Field(
        None, min_length=1, max_length=12, strict=False, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def check_outages(self) -> Self:
        until = [0] * 12
        for event in sorted(self.outages or (), key=lambda e: e.start):
            first = event.first_line - 1
            if first + event.lines > len(until) or event.available > self.rush_limit:
                raise ValueError("Outage exceeds line range or normal flexible capacity")
            for i in range(first, first + event.lines):
                if until[i] >= event.start:
                    raise ValueError("Capacity outages overlap on a production line")
                until[i] = event.start + event.months - 1
        return self

    def observed(self, month: int, count: int) -> list[int]:
        """Read only after issuing the bookings for this month."""
        limits = [self.rush_limit] * count
        for event in self.outages or ():
            if event.start <= month < event.start + event.months:
                first = event.first_line - 1
                limits[first : first + event.lines] = [event.available] * event.lines
        return limits


@dataclass(frozen=True)
class CapacityResult:
    flexible: int
    available: int
    own: int
    requested: int
    granted: int
    denied: int
    rerouted: int
    unmet: int
    quota: int
    used: int
    earned: Decimal


def summarize(rows: list[CapacityResult]) -> CapacityResult:
    return CapacityResult(
        **{f.name: sum(getattr(row, f.name) for row in rows) for f in fields(CapacityResult)}
    )


@dataclass(frozen=True)
class LineEstimate:
    slots: int
    used: int
    earned: Decimal
    unit_value: Decimal
    scenarios: int
    denied_scenarios: int
    expected_loss: Decimal


SwitchReason = Literal[
    "FIXED", "HISTORY", "LEADER", "THRESHOLD", "HOLD", "FRAGILE", "SWITCH", "FALLBACK"
]


@dataclass(frozen=True)
class SwitchReview:
    reason: SwitchReason
    months_held: int
    wins: int
    lead: Decimal
    without_best: Decimal
    early_lead: Decimal
    late_lead: Decimal
    hurdle: Decimal


def line_evidence(
    history: list[CapacityResult], group_slots: int, group_value: Decimal, prior: int
) -> tuple[int, Decimal]:
    """Return a denominator and numerator for the line's pooled value per offered slot."""
    slots = sum(r.quota for r in history)
    value = max(Decimal(0), sum((r.earned for r in history), Decimal(0)))
    if not group_slots or not prior:
        return max(1, slots), value
    return (slots + prior) * group_slots, value * group_slots + prior * group_value
