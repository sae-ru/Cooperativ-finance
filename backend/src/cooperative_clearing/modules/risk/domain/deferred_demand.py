"""Per-buyer FIFO order cohorts and the opportunity cost of locked compensation funds."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from cooperative_clearing.modules.risk.domain.demand_forecast import DemandShock
from cooperative_clearing.modules.risk.domain.order_priority import (
    OrderImpact,
    OrderLedger,
    OrderPolicy,
    PriorityAudit,
)

Wait = Annotated[int, Field(strict=True, ge=0, le=12)]


class DemandPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    shocks: tuple[DemandShock, ...] | None = Field(
        None, min_length=1, max_length=12, exclude_if=lambda v: v is None
    )
    priority: OrderPolicy | None = Field(None, exclude_if=lambda v: v is None)
    quiet_every: int = Field(0, strict=True, ge=0, le=12, exclude_if=lambda v: v == 0)
    wait_months: Wait = 2
    buyer_waits: tuple[Wait, ...] | None = Field(
        None, min_length=1, max_length=100, exclude_if=lambda v: v is None
    )
    recovery_months: int = Field(1, strict=True, ge=0, le=6)
    reserve_cost_bps: int = Field(100, strict=True, ge=0, le=10000)


@dataclass(frozen=True)
class DemandFlow:
    arrivals: int = 0
    immediate: int = 0
    deferred: int = 0
    delayed: int = 0
    expired: int = 0
    recovered: int = 0
    lost: int = 0
    pending: int = 0
    recoverable: int = 0
    additional: int = 0
    wait_sum: int = 0
    max_wait: int = 0
    waiting: int = 0

    def combine(self, other: "DemandFlow", *, successive: bool) -> "DemandFlow":
        """Closing stocks carry forward over time and add across buyers."""
        return DemandFlow(
            self.arrivals + other.arrivals,
            self.immediate + other.immediate,
            self.deferred + other.deferred,
            self.delayed + other.delayed,
            self.expired + other.expired,
            self.recovered + other.recovered,
            self.lost + other.lost,
            other.pending if successive else self.pending + other.pending,
            other.recoverable if successive else self.recoverable + other.recoverable,
            self.additional + other.additional,
            self.wait_sum + other.wait_sum,
            max(self.max_wait, other.max_wait),
            self.waiting + other.waiting,
        )


@dataclass(frozen=True)
class DemandMonth(DemandFlow):
    frozen: int = 0
    cost: Decimal = Decimal(0)
    priority: Annotated[OrderImpact | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class DemandAudit:
    totals: DemandMonth
    buyers: list[DemandFlow]
    net_margin: Decimal
    priority: Annotated[PriorityAudit | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class _Cohort:
    placed: int
    lots: int
    urgent: bool = False


class DemandBook:
    """Only actual paid deliveries clear orders. Eligibility alone never counts as a sale."""

    def __init__(
        self,
        policy: DemandPolicy,
        buyers: int,
        *,
        prioritize: bool = False,
        price: int = 10,
        cost: int = 6,
        freight: int = 1,
        reference: str = "LOCAL",
        peer: OrderLedger | None = None,
        local: OrderLedger | None = None,
    ) -> None:
        self.policy = policy
        self.prioritize = prioritize
        self.price = price
        self.cutoff = cost + freight
        self.ledger = (
            OrderLedger(policy.priority, price, cost, reference, peer, local)
            if policy.priority
            else None
        )
        self.losses = [0] * buyers
        self.wait_by_lot: list[list[int]] = [[] for _ in range(buyers)]
        self.waits = policy.buyer_waits or (policy.wait_months,) * buyers
        if buyers <= 0 or len(self.waits) != buyers:
            raise ValueError("one deadline per buyer required")
        self.month = 0
        self.frozen = 0
        self.queues: list[list[_Cohort]] = [[] for _ in self.waits]
        self.totals = [DemandFlow() for _ in self.waits]

    def offers(self) -> list[int]:
        return [r.pending + r.recoverable for r in self.totals]

    def supplemental(self, i: int) -> tuple[int, int]:
        """Count only old lots whose current value covers incremental resource cost."""
        row = self.totals[i]
        rule = self.policy.priority
        if not rule or not self.prioritize:
            return row.pending, row.recoverable
        active = retry = 0
        for cohort in self.queues[i]:
            age = self.month + 1 - cohort.placed
            if self.price * rule.value_bps(age) <= self.cutoff * 10000:
                continue
            if age <= self.waits[i]:
                active += cohort.lots
            else:
                retry += cohort.lots
        return active, retry if active == row.pending else 0

    def _serve(self, i: int, arrivals: int, delivered: int, minimum: int) -> DemandFlow:
        wait = self.waits[i]
        # Each buyer has a single deadline. Retries follow all active orders.
        active: list[_Cohort] = []
        lapsed: list[_Cohort] = []
        for batch in self.queues[i]:
            (active if self.month - batch.placed <= wait else lapsed).append(batch)
        rule = self.policy.priority
        urgent, _, floor = rule.tiers(i, self.month, arrivals) if rule else (0, 0, 0)
        floor = max(floor, minimum)
        rush = _Cohort(self.month, urgent, True)
        if rule and self.prioritize:
            # Keep FIFO within each economic tier. A stale lot below cost
            # cannot consume a slot needed by a viable order.
            def stale(c: _Cohort) -> bool:
                return self.price * rule.value_bps(self.month - c.placed) <= self.cutoff * 10000

            ordered = [
                rush,
                _Cohort(self.month, floor - urgent),
                *(c for c in active if not stale(c)),
                _Cohort(self.month, arrivals - floor),
                *(c for c in active if stale(c)),
                *sorted(lapsed, key=stale),
            ]
        else:
            ordered = [*active, rush, _Cohort(self.month, arrivals - urgent), *lapsed]
        self.losses[i] = 0
        self.wait_by_lot[i] = []
        queue = []
        remaining = delivered
        immediate = delayed = recovered = expired = lost = pending = retry = wait_sum = longest = 0
        for batch in ordered:
            age = self.month - batch.placed
            count = min(batch.lots, remaining)
            remaining -= count
            if count:
                if rule:
                    discount = 10000 - rule.value_bps(age)
                    self.losses[i] += count * discount
                    if rule.forecast:
                        self.wait_by_lot[i].extend([discount] * count)
                wait_sum += count * age
                longest = max(longest, age)
                if age == 0:
                    immediate += count
                elif age <= wait:
                    delayed += count
                else:
                    recovered += count
            left = batch.lots - count
            if not left:
                continue
            if batch.urgent:
                expired += left
                lost += left
                continue
            if age == wait:
                expired += left
            if age >= wait + self.policy.recovery_months:
                lost += left
                continue
            if age < wait:
                pending += left
            else:
                retry += left
            queue.append(_Cohort(batch.placed, left))
        self.queues[i] = sorted(queue, key=lambda b: b.placed)
        before = self.totals[i]
        if (
            remaining
            or before.pending + arrivals != immediate + delayed + expired + pending
            or before.recoverable + expired != lost + recovered + retry
        ):
            raise AssertionError("unmatched delivery or vanished order")
        return DemandFlow(
            arrivals,
            immediate,
            arrivals - immediate,
            delayed,
            expired,
            recovered,
            lost,
            pending,
            retry,
            max(0, delivered - arrivals),
            wait_sum,
            longest,
            before.pending,
        )

    def _report(
        self, flows: list[DemandFlow], frozen: int, priority: OrderImpact | None = None
    ) -> DemandMonth:
        total = DemandFlow()
        for flow in flows:
            total = total.combine(flow, successive=False)
        return DemandMonth(
            **vars(total),
            frozen=frozen,
            priority=priority,
            cost=Decimal(frozen * self.policy.reserve_cost_bps).scaleb(-4),
        )

    def close(
        self,
        arrivals: list[int],
        deliveries: list[int],
        opening: int,
        *,
        minimum: list[int] | None = None,
    ) -> DemandMonth:
        if (
            opening < 0
            or (
                minimum is not None
                and (
                    not self.prioritize
                    or len(minimum) != len(arrivals)
                    or any(not 0 <= q <= a for q, a in zip(minimum, arrivals, strict=True))
                )
            )
            or len(arrivals) != len(self.waits)
            or len(deliveries) != len(self.waits)
            or any(
                a < 0 or not 0 <= n <= a + backlog
                for a, n, backlog in zip(arrivals, deliveries, self.offers(), strict=True)
            )
        ):
            raise ValueError("invalid volume or reserve")
        self.month += 1
        self.frozen += opening
        flows = []
        for i, (a, n) in enumerate(zip(arrivals, deliveries, strict=True)):
            flow = self._serve(i, a, n, minimum[i] if minimum else 0)
            flows.append(flow)
            self.totals[i] = self.totals[i].combine(flow, successive=True)
        impact = (
            self.ledger.close(
                arrivals,
                [r.immediate for r in flows],
                [r.delayed + r.recovered for r in flows],
                self.losses,
                minimum,
            )
            if self.ledger
            else None
        )
        return self._report(flows, opening, impact)

    def audit(
        self, margin: int, expenses: int = 0, *, capacity_cost: Decimal = Decimal(0)
    ) -> DemandAudit:
        total = self._report(self.totals, self.frozen)
        charges = total.cost + capacity_cost
        impact = (
            self.ledger.audit(total.immediate + total.delayed + total.recovered, expenses + charges)
            if self.ledger
            else None
        )
        return DemandAudit(total, self.totals.copy(), Decimal(margin) - charges, impact)
