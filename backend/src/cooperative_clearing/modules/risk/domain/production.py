"""Finite daily shifts and shared, already purchased inputs for voluntary orders."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal, localcontext
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from cooperative_clearing.modules.risk.domain.types import risk_error

ZERO = Decimal(0)
Code = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_\u0410-\u044f\u0401\u0451-]{1,32}$")]
Amount = Annotated[Decimal, Field(ge=0, max_digits=26, decimal_places=12)]
Positive = Annotated[Decimal, Field(gt=0, max_digits=26, decimal_places=12)]
Day = Annotated[int, Field(strict=True, ge=1, le=28)]
Minutes = Annotated[int, Field(strict=True, ge=0, le=1440)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Material(Input):
    code: Code
    unit: str = Field(min_length=1, max_length=32)
    stock: Amount
    booked: Amount = ZERO
    price: Amount
    lot_id: UUID | None = None


class Shift(Input):
    code: Code
    day: Day
    minutes: Minutes
    booked: Minutes = 0
    rate: Amount


class Job(Input):
    machine: Code
    day: Day
    minutes: Positive
    setup: Minutes = 0
    parts: dict[Code, Positive] = Field(min_length=1, max_length=24)
    extra: Amount = ZERO
    fixed: Amount = ZERO


class RecipePair(Input):
    original: Job
    alternative: Job


class ProductionPlan(Input):
    start: date
    materials: list[Material] = Field(min_length=1, max_length=24)
    machines: list[Shift] = Field(min_length=1, max_length=24)
    jobs: dict[str, RecipePair] = Field(min_length=1, max_length=6)


@dataclass(frozen=True, slots=True)
class Batch:
    order: str
    maker: str
    day: date
    quantity: Decimal
    machine: str
    minutes: int
    parts: dict[str, Decimal]
    materials_cost: Decimal
    outlay: Decimal
    cost: Decimal
    unit_cost: Decimal
    margin: Decimal


@dataclass(frozen=True, slots=True)
class ResourceLoad:
    code: str
    unit: str
    day: date | None
    available: Decimal
    used: Decimal


@dataclass(frozen=True, slots=True)
class Period:
    through: date
    arrears: Decimal
    repaid: Decimal
    shifted: Decimal
    new_debtors: int
    delayed_payments: int
    lost: Decimal
    funds: Decimal
    realized_margin: Decimal


@dataclass(frozen=True, slots=True)
class Projection:
    batches: list[Batch]
    resources: list[ResourceLoad]
    total_cost: Decimal
    outlay: Decimal
    margin: Decimal
    periods: list[Period] = field(default_factory=list)


@dataclass(frozen=True)
class Order:
    key: str
    original: str
    replacement: str
    quantity: Decimal
    revenue: Decimal
    deadlines: tuple[date, date]


@dataclass(frozen=True)
class Schedule:
    plan: ProductionPlan
    batches: dict[tuple[str, bool], Batch]
    deadlines: dict[tuple[str, bool], date]

    def allocate(
        self, selected: set[str], cash: dict[str, Decimal]
    ) -> tuple[Projection | None, str | None]:
        """Rebuild the entire basket. A replaced recipe consumes no input twice."""
        used: dict[str, Decimal] = defaultdict(Decimal)
        loads: dict[tuple[str, date], int] = defaultdict(int)
        jobs = []
        for key in sorted(self.plan.jobs):
            index = (key, key in selected)
            batch = self.batches[index]
            if batch.day > self.deadlines[index]:
                return None, "deadline"
            for code, amount in batch.parts.items():
                used[code] += amount
            loads[batch.machine, batch.day] += batch.minutes
            jobs.append(batch)
        resources = []
        for m in self.plan.materials:
            free = m.stock - m.booked
            if used[m.code] > free:
                return None, "material"
            resources.append(ResourceLoad(m.code, m.unit, None, free, used[m.code]))
        for shift in self.plan.machines:
            when = self.plan.start + timedelta(days=shift.day - 1)
            minutes = loads[shift.code, when]
            free_minutes = shift.minutes - shift.booked
            if minutes > free_minutes:
                return None, "equipment"
            resources.append(
                ResourceLoad(shift.code, "min", when, Decimal(free_minutes), Decimal(minutes))
            )
        if any(b.order in selected and b.margin < 0 for b in jobs):
            return None, "below_cost"
        # External operating costs are prepaid. The priced material was already
        # bought. It consumes inventory and affects profit, not another cash payment.
        prepaid: dict[str, Decimal] = defaultdict(Decimal)
        for b in jobs:
            prepaid[b.maker] += b.outlay
        if any(cash[m] < amount for m, amount in prepaid.items()):
            return None, "working_capital"
        for producer, amount in prepaid.items():
            cash[producer] -= amount
        return Projection(
            sorted(jobs, key=lambda b: (b.day, b.machine, b.order)),
            resources,
            sum((b.cost for b in jobs), ZERO),
            sum(prepaid.values(), ZERO),
            sum((b.margin for b in jobs), ZERO),
        ), None


def make_batch(
    order: Order,
    job: Job,
    slot: Shift,
    materials: dict[str, Material],
    start: date,
    scale: int,
    *,
    alternative: bool = False,
) -> Batch:
    """Cost one run. A pooled order pays for setup once."""
    quantum = Decimal(1).scaleb(-scale)
    with localcontext(prec=112):
        qty = order.quantity
        parts = {k: qty * v for k, v in job.parts.items()}
        if any(n != n.quantize(Decimal("1e-12")) for n in parts.values()):
            raise risk_error("PRODUCTION_INVALID")
        minutes = int((job.setup + qty * job.minutes).to_integral_value(rounding=ROUND_CEILING))
        raw = sum((materials[k].price * n for k, n in parts.items()), ZERO).quantize(
            quantum, rounding=ROUND_CEILING
        )
        outlay = (minutes * slot.rate + job.fixed + qty * job.extra).quantize(
            quantum, rounding=ROUND_CEILING
        )
        cost = raw + outlay
        return Batch(
            order.key,
            order.replacement if alternative else order.original,
            start + timedelta(days=job.day - 1),
            qty,
            job.machine,
            minutes,
            parts,
            raw,
            outlay,
            cost,
            (cost / qty).quantize(Decimal("1e-12"), rounding=ROUND_CEILING),
            order.revenue - cost,
        )


def prepare(plan: ProductionPlan, orders: list[Order], start: date, scale: int) -> Schedule:
    materials = {m.code: m for m in plan.materials}
    shifts = {(s.code, s.day): s for s in plan.machines}
    lots = [m.lot_id for m in plan.materials if m.lot_id is not None]
    if (
        start != plan.start
        or not 0 <= scale <= 12
        or set(plan.jobs) != {o.key for o in orders}
        or len(plan.jobs) != len(orders)
        or len(set(lots)) != len(lots)
        or len({k.casefold() for k in materials}) != len(plan.materials)
        or len({(s.code.casefold(), s.day) for s in plan.machines}) != len(plan.machines)
        or any(m.booked > m.stock for m in materials.values())
        or any(s.booked > s.minutes for s in shifts.values())
    ):
        raise risk_error("PRODUCTION_INVALID")
    batches = {}
    deadlines = {}
    with localcontext(prec=112):
        for order in orders:
            pair = plan.jobs[order.key]
            for alt, job in enumerate((pair.original, pair.alternative)):
                slot = shifts.get((job.machine, job.day))
                if not slot or not job.parts.keys() <= materials.keys():
                    raise risk_error("PRODUCTION_INVALID")
                idx = (order.key, bool(alt))
                batches[idx] = make_batch(
                    order, job, slot, materials, start, scale, alternative=bool(alt)
                )
                deadlines[idx] = order.deadlines[alt]
    return Schedule(plan, batches, deadlines)
