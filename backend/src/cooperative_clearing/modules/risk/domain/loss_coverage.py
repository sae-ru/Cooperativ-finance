"""Allocation of one adjudicated loss. Only the first scenario is executable."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum

from cooperative_clearing.modules.risk.domain.reserve import ZERO, _split
from cooperative_clearing.modules.risk.domain.types import (
    FaultClass,
    exact_amount,
    exact_ratio,
    risk_error,
)


class Layer(StrEnum):
    ROLE = "ROLE"
    DEBTOR = "DEBTOR"
    SURETY = "SURETY"


class Order(StrEnum):
    ROLE_FIRST = "ROLE_FIRST_V1"
    GUARANTEE_FIRST = "GUARANTEE_FIRST"
    PROPORTIONAL = "PROPORTIONAL"


@dataclass(frozen=True, slots=True)
class LossSource:
    key: str
    layer: Layer
    capacity: Decimal
    ratio: Decimal = Decimal(1)
    fault: FaultClass = FaultClass.NEGLIGENCE
    role_loss: Decimal | None = None
    final: bool = True


@dataclass(frozen=True, slots=True)
class Scenario:
    order: Order
    amounts: dict[str, Decimal]
    role: Decimal
    debtor: Decimal
    surety: Decimal
    uncovered: Decimal


@dataclass(frozen=True, slots=True)
class CoveragePlan:
    net: Decimal
    waiting: bool
    layers: dict[str, Layer]
    limits: dict[str, Decimal]
    scenarios: tuple[Scenario, ...]

    def next_amounts(
        self, settled: Mapping[str, Decimal], pending: Mapping[str, Decimal]
    ) -> dict[str, Decimal]:
        """A hold is not a payment. Never skip a layer or collect the same tranche twice."""
        assigned = self.scenarios[0].amounts
        if self.waiting:
            return {}
        if settled.keys() & pending.keys() or (settled.keys() | pending.keys()) - assigned.keys():
            raise risk_error("COMPENSATION_SHARED_LOSS_REVIEW_REQUIRED", 409)
        for key, value in (*settled.items(), *pending.items()):
            if (
                value <= 0
                or value > assigned[key]
                or (len(assigned) > 1 and value != assigned[key])
            ):
                raise risk_error("COMPENSATION_SHARED_LOSS_REVIEW_REQUIRED", 409)
        later_settled = set(settled)
        for layer in Layer:
            later_settled.difference_update(k for k in settled if self.layers[k] == layer)
            due = {
                key: value
                for key, value in assigned.items()
                if self.layers[key] == layer and value > 0 and key not in settled
            }
            if due:
                if later_settled or pending.keys() - due.keys():
                    raise risk_error("COMPENSATION_SHARED_LOSS_REVIEW_REQUIRED", 409)
                return {k: v for k, v in due.items() if k not in pending}
        return {}


def _units(value: Decimal, scale: int) -> int:
    units = exact_amount(value, allow_zero=True).scaleb(scale)
    if units != units.to_integral_value():
        raise risk_error("COVERAGE_INVALID")
    return int(units)


def _limit(source: LossSource, net: int, scale: int) -> int:
    capacity = _units(source.capacity, scale)
    fraction = int(exact_ratio(source.ratio).scaleb(6))
    limit = min(capacity, net * fraction // 1_000_000)
    if not source.final or source.fault == FaultClass.FORCE_MAJEURE:
        return 0
    if source.layer == Layer.ROLE:
        if source.role_loss is None or source.fault == FaultClass.GOOD_FAITH_ERROR:
            return 0
        limit = min(limit, _units(source.role_loss, scale))
    return limit


def _scenario(
    order: Order, layers: dict[str, Layer], caps: dict[str, int], net: int, scale: int
) -> Scenario:
    groups = {
        Order.ROLE_FIRST: ((Layer.ROLE,), (Layer.DEBTOR,), (Layer.SURETY,)),
        Order.GUARANTEE_FIRST: ((Layer.DEBTOR,), (Layer.SURETY,), (Layer.ROLE,)),
        Order.PROPORTIONAL: (tuple(Layer),),
    }
    remaining = net
    totals = dict.fromkeys(Layer, 0)
    amounts: dict[str, Decimal] = {}
    for group in groups[order]:
        needs = {k: n for k, n in caps.items() if layers[k] in group}
        for key, value in _split(needs, remaining).items():
            totals[layers[key]] += value
            amounts[key] = Decimal(value).scaleb(-scale)
            remaining -= value
    role, debtor, surety = (Decimal(totals[layer]).scaleb(-scale) for layer in Layer)
    return Scenario(order, amounts, role, debtor, surety, Decimal(remaining).scaleb(-scale))


def compare_coverage(
    loss: Decimal, sources: Sequence[LossSource], *, returned: Decimal = ZERO, scale: int = 12
) -> CoveragePlan:
    """Use the same capacities, money step and restoration for every counterfactual."""
    with localcontext(prec=80):
        if not 0 <= scale <= 12:
            raise risk_error("COVERAGE_INVALID")
        net = _units(loss, scale) - _units(returned, scale)
        ordered = sorted(sources, key=lambda s: s.key)
        layers = {s.key: s.layer for s in ordered}
        if net < 0 or len(layers) != len(sources) or "" in layers:
            raise risk_error("COVERAGE_INVALID")
        waiting = any(not s.final for s in ordered)
        caps = {s.key: _limit(s, net, scale) for s in ordered}
        if waiting:
            caps = dict.fromkeys(caps, 0)
        return CoveragePlan(
            Decimal(net).scaleb(-scale),
            waiting,
            layers,
            {k: Decimal(n).scaleb(-scale) for k, n in caps.items()},
            tuple(_scenario(order, layers, caps, net, scale) for order in Order),
        )
