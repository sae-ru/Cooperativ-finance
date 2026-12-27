"""Paired losses with no assumed replenishment between two independent rulings."""

from dataclasses import replace
from decimal import Decimal
from random import Random
from typing import TypedDict

from cooperative_clearing.modules.risk.domain.loss_coverage import (
    Layer,
    LossSource,
    Order,
    Scenario,
    compare_coverage,
)
from cooperative_clearing.modules.risk.domain.types import FaultClass


class Totals(TypedDict):
    order: str
    role: int
    debtor: int
    surety: int
    gap: int
    role_only_gap: int
    surety_only_gap: int
    role_only_short: int
    surety_only_short: int


class Report(TypedDict):
    draws: int
    first_loss: int
    examples: dict[str, object]
    repeat: list[Totals]


def _examples() -> dict[str, object]:
    role = LossSource("role", Layer.ROLE, Decimal(90), role_loss=Decimal(60))
    own = LossSource("debtor", Layer.DEBTOR, Decimal(30))
    a = LossSource("a", Layer.SURETY, Decimal(50))
    b = LossSource("b", Layer.SURETY, Decimal(30))
    sources = [role, own, a, b]
    cases = {
        "overlap": (120, 20, sources),
        "insufficient": (240, 0, sources),
        "no_role_finding": (120, 20, [replace(role, role_loss=None), own, a, b]),
        "limited_surety": (120, 0, [own, replace(a, ratio=Decimal("0.25")), b]),
        "full_return": (120, 120, sources),
        "appeal": (120, 20, [replace(role, final=False), own, a, b]),
        "force_majeure": (120, 20, [replace(s, fault=FaultClass.FORCE_MAJEURE) for s in sources]),
    }
    result: dict[str, object] = {}
    for name, (loss, returned, claims) in cases.items():
        plan = compare_coverage(Decimal(loss), claims, returned=Decimal(returned), scale=0)
        result[name] = {
            "gross": loss,
            "returned": returned,
            "waiting": plan.waiting,
            "orders": {
                s.order.value: {
                    "by_source": {k: int(v) for k, v in s.amounts.items()},
                    "uncovered": int(s.uncovered),
                }
                for s in plan.scenarios
            },
        }
    return result


def _repeat(sources: list[LossSource], first: Scenario, second: int, layer: Layer) -> int:
    # A separate incident with fresh consent for only one eligible class of collateral.
    available = [
        replace(s, capacity=s.capacity - first.amounts[s.key], role_loss=Decimal(second))
        for s in sources
        if s.layer == layer
    ]
    plan = compare_coverage(Decimal(second), available, scale=0)
    later = next(s for s in plan.scenarios if s.order == first.order)
    if any(later.amounts[s.key] > s.capacity for s in available):
        raise AssertionError("reused exhausted collateral")
    if sum(later.amounts.values()) + later.uncovered != second:
        raise AssertionError("second loss not reconciled")
    return int(later.uncovered)


def stress_coverage(seed: int, draws: int) -> Report:
    rng = Random(seed)
    rows = [
        Totals(
            order=order.value,
            role=0,
            debtor=0,
            surety=0,
            gap=0,
            role_only_gap=0,
            surety_only_gap=0,
            role_only_short=0,
            surety_only_short=0,
        )
        for order in Order
    ]
    total = 0
    for _ in range(draws):
        loss = rng.randint(40, 220)
        returned = rng.randint(0, loss // 3)
        second = rng.randint(20, 100)
        sources = [
            LossSource(
                "role",
                Layer.ROLE,
                Decimal(rng.randint(10, 100)),
                role_loss=Decimal(rng.randint(0, loss)),
            ),
            LossSource("debtor", Layer.DEBTOR, Decimal(rng.randint(0, 60))),
            LossSource("a", Layer.SURETY, Decimal(rng.randint(0, 70))),
            LossSource("b", Layer.SURETY, Decimal(rng.randint(0, 50))),
        ]
        plan = compare_coverage(Decimal(loss), sources, returned=Decimal(returned), scale=0)
        total += int(plan.net)
        for row, first in zip(rows, plan.scenarios, strict=True):
            if (
                sum(first.amounts.values()) + first.uncovered != plan.net
                or any(v < 0 or v > plan.limits[k] for k, v in first.amounts.items())
                or first.uncovered != plan.scenarios[0].uncovered
            ):
                raise AssertionError("first loss or cap not reconciled")
            row["role"] += int(first.role)
            row["debtor"] += int(first.debtor)
            row["surety"] += int(first.surety)
            row["gap"] += int(first.uncovered)
            role_gap = _repeat(sources, first, second, Layer.ROLE)
            surety_gap = _repeat(sources, first, second, Layer.SURETY)
            row["role_only_gap"] += role_gap
            row["surety_only_gap"] += surety_gap
            row["role_only_short"] += int(role_gap > 0)
            row["surety_only_short"] += int(surety_gap > 0)
    return Report(draws=draws, first_loss=total, examples=_examples(), repeat=rows)
