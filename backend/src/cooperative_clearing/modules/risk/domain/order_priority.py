"""Order service constraints and matched per-buyer welfare accounting."""

from dataclasses import dataclass, fields
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from cooperative_clearing.modules.risk.domain.demand_forecast import ForecastPolicy

Lots = Annotated[int, Field(strict=True, ge=0, le=3)]
Start = Annotated[int, Field(strict=True, ge=1, le=120)]


class OrderPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    forecast: ForecastPolicy | None = Field(None, exclude_if=lambda v: v is None)
    urgent_lots: Lots = 1
    new_bps: int = Field(5000, strict=True, ge=0, le=10000)
    wait_cost_bps: int = Field(750, strict=True, ge=0, le=10000)
    urgent_by_buyer: tuple[Lots, ...] | None = Field(
        None, min_length=12, max_length=12, exclude_if=lambda v: v is None
    )
    first_months: tuple[Start, ...] | None = Field(
        None, min_length=12, max_length=12, exclude_if=lambda v: v is None
    )

    def start(self, i: int) -> int:
        return self.first_months[i] if self.first_months else 1

    def tiers(self, i: int, month: int, arrivals: int) -> tuple[int, int, int]:
        """Cumulative claims for urgent, first-time and protected current orders."""
        if month < self.start(i):
            return 0, 0, 0
        urgent = min(
            arrivals, self.urgent_by_buyer[i] if self.urgent_by_buyer else self.urgent_lots
        )
        entry = arrivals if month == self.start(i) else urgent
        floor = (arrivals * self.new_bps + 9999) // 10000
        return urgent, entry, max(entry, floor)

    def value_bps(self, age: int) -> int:
        return max(0, 10000 - age * self.wait_cost_bps)


@dataclass(frozen=True)
class OrderImpact:
    immediate: int
    urgent: int
    urgent_filled: int
    first: int
    first_filled: int
    protected: int
    protected_filled: int
    displaced: int
    urgent_displaced: int
    first_displaced: int
    local_shortfall: int
    wait_loss: Decimal
    late_value: Decimal


def total(rows: list[OrderImpact]) -> OrderImpact:
    return OrderImpact(
        **{f.name: sum(getattr(row, f.name) for row in rows) for f in fields(OrderImpact)}
    )


@dataclass(frozen=True)
class PriorityAudit:
    reference: str
    totals: OrderImpact
    buyers: list[OrderImpact]
    value: Decimal
    difference: Decimal


class OrderLedger:
    """Count a shortfall at its own date and buyer, before any aggregation."""

    def __init__(
        self,
        policy: OrderPolicy,
        price: int,
        cost: int,
        reference: str,
        peer: "OrderLedger | None",
        local: "OrderLedger | None" = None,
    ) -> None:
        self.policy = policy
        self.price = price
        self.cost = cost
        self.reference = reference
        self.peer = peer
        self.local = local
        self.history: list[list[OrderImpact]] = []
        self.value = Decimal(0)

    def close(
        self,
        arrivals: list[int],
        immediate: list[int],
        late: list[int],
        losses: list[int],
        minimum: list[int] | None = None,
    ) -> OrderImpact:
        index = len(self.history)
        rows = []
        for i, now in enumerate(immediate):
            urgent, _, floor = self.policy.tiers(i, index + 1, arrivals[i])
            if minimum:
                floor = max(floor, minimum[i])
            first = arrivals[i] if self.policy.start(i) == index + 1 else 0
            prior = self.peer.history[index][i] if self.peer else None
            displaced = max(0, prior.immediate - now) if prior else 0
            missed = max(0, prior.urgent_filled - min(urgent, now)) if prior else 0
            loss = Decimal(losses[i] * self.price).scaleb(-4)
            rows.append(
                OrderImpact(
                    now,
                    urgent,
                    min(urgent, now),
                    first,
                    min(first, now),
                    floor,
                    min(floor, now),
                    displaced,
                    missed,
                    displaced if first else 0,
                    max(0, self.local.history[index][i].immediate - now) if self.local else 0,
                    loss,
                    self.price * late[i] - loss,
                )
            )
        self.history.append(rows)
        return total(rows)

    def audit(self, produced: int, charges: Decimal) -> PriorityAudit:
        buyers = [total(list(series)) for series in zip(*self.history, strict=True)]
        totals = total(buyers)
        self.value = (self.price - self.cost) * produced - totals.wait_loss - charges
        difference = self.value - self.peer.value if self.peer else Decimal(0)
        return PriorityAudit(self.reference, totals, buyers, self.value, difference)
