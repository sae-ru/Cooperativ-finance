"""Issue one forecast per cutoff. Only closed arrival cohorts enter the window."""

from dataclasses import dataclass, fields

from pydantic import BaseModel, ConfigDict, Field


class ForecastPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    window: int = Field(8, strict=True, ge=1, le=24)
    season: int = Field(4, strict=True, ge=0, le=12)
    horizon: int = Field(3, strict=True, ge=1, le=12)
    buffer_bps: int = Field(5000, strict=True, ge=0, le=10000)
    max_extra: int = Field(2, strict=True, ge=0, le=3)


class DemandForecaster:
    def __init__(self, policy: ForecastPolicy, starts: list[int], capacity: int) -> None:
        self.policy, self.starts, self.capacity = policy, starts, capacity
        self.history: list[list[int]] = []
        self.misses: list[list[int]] = []

    def _estimate(self, i: int, month: int) -> int:
        if month < self.starts[i]:
            return 0
        p = self.policy
        start = max(self.starts[i] - 1, len(self.history) - p.window)
        sample = range(start, len(self.history))
        if not sample:
            return self.capacity
        matching = [j for j in sample if p.season and (month - j - 1) % p.season == 0]
        observations = matching or list(sample)
        n = len(observations)
        return (sum(self.history[j][i] for j in observations) + n - 1) // n

    def outlook(self) -> list[list[int]]:
        return [
            [self._estimate(i, len(self.history) + lead) for i in range(len(self.starts))]
            for lead in range(1, self.policy.horizon + 1)
        ]

    def reserve(self) -> list[int]:
        recent = self.misses[-self.policy.window :]
        return [
            min(
                self.capacity,
                self._estimate(i, len(self.history) + 1)
                + (max((row[i] for row in recent), default=0) * self.policy.buffer_bps + 9999)
                // 10000,
            )
            for i in range(len(self.starts))
        ]

    def record(self, arrivals: list[int]) -> None:
        if len(arrivals) != len(self.starts) or any(not 0 <= n <= self.capacity for n in arrivals):
            raise ValueError("invalid observed demand")
        self.misses.append(
            [max(0, n - self._estimate(i, len(self.history) + 1)) for i, n in enumerate(arrivals)]
        )
        self.history.append(arrivals.copy())


def free_stock(closing: int, guaranteed: int, capacity: int) -> int:
    """Only use stock that the smallest next shipment can replace above the tank limit."""
    return max(0, min(closing, closing + guaranteed - capacity))


def free_wallet(
    closing: int,
    *,
    paid: int,
    closing_wage: int,
    months: int,
    price: int,
    capacity: int,
    income: int,
    floor: int,
) -> int:
    """Protect every remaining full-price purchase even under sustained income stress."""
    need = floor + months * max(0, capacity * price - income)
    return max(0, closing - paid - max(closing_wage, need))


@dataclass(frozen=True)
class CapacityUse:
    capacity: int
    predicted: int
    error: int
    shortfall: int
    reserved: int
    protected: int
    quota: int
    used: int
    received: int
    current: int


def total(rows: list[CapacityUse]) -> CapacityUse:
    return CapacityUse(
        **{f.name: sum(getattr(row, f.name) for row in rows) for f in fields(CapacityUse)}
    )


@dataclass(frozen=True)
class ForecastMonth(CapacityUse):
    outlook: list[int]
    free_stock: int
    eligible: int
    affordable: int
    spent: int
    wages: int
    maker_surplus: int


@dataclass(frozen=True)
class ForecastAudit(CapacityUse):
    buyers: list[CapacityUse]
    eligible: int
    affordable: int
    outlook: list[int]
