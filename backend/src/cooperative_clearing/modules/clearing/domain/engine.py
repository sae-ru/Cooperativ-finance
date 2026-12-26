"""Versioned deterministic clearing engine without I/O or clock access."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_UP, Decimal, localcontext
from enum import StrEnum

from cooperative_clearing.modules.journal.domain.crypto import payload_hash
from cooperative_clearing.shared.domain.errors import DomainError

ALGORITHM_VERSION = "1.1.0"
LEGACY_VERSION = "1.0.0"
# Numeric(38, 12) plus room for aggregate totals and products of two quantities.
CALCULATION_PRECISION = 80


class ClearingCycleStatus(StrEnum):
    DRAFT = "DRAFT"
    COLLECTING = "COLLECTING"
    INPUT_FROZEN = "INPUT_FROZEN"
    PREVIEWED = "PREVIEWED"
    DISPUTE_WINDOW = "DISPUTE_WINDOW"
    DISPUTED = "DISPUTED"
    READY_TO_FINALIZE = "READY_TO_FINALIZE"
    FINALIZED = "FINALIZED"
    RECONCILED = "RECONCILED"
    CANCELLED = "CANCELLED"
    FAILED_FINALIZATION = "FAILED_FINALIZATION"
    SUPERSEDED = "SUPERSEDED"


class ClearingPolicyStatus(StrEnum):
    PROPOSED = "PROPOSED"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class ClearingDisputeStatus(StrEnum):
    OPEN = "OPEN"
    UPHELD = "UPHELD"
    REJECTED = "REJECTED"


class RoundingMode(StrEnum):
    DOWN = "DOWN"
    HALF_EVEN = "HALF_EVEN"


@dataclass(frozen=True, slots=True)
class ClearingPolicyParameters:
    policy_version: int
    algorithm_id: str
    algorithm_version: str
    decimal_scale: int
    rounding_mode: RoundingMode
    minimum_operation: Decimal
    max_iterations: int
    max_cycle_length: int
    liquidity_order: tuple[str, ...] = ("A", "B", "C", "D", "E", "UNASSESSED")

    def validate(self) -> "ClearingPolicyParameters":
        if self.policy_version < 1:
            raise clearing_error("POLICY_VERSION_INVALID")
        if self.algorithm_id not in {
            "LOCAL_NETTING",
            "FEDERATED_NETTING",
        } or self.algorithm_version not in {LEGACY_VERSION, ALGORITHM_VERSION}:
            raise clearing_error("ALGORITHM_VERSION_UNSUPPORTED", 409)
        if not 0 <= self.decimal_scale <= 12:
            raise clearing_error("DECIMAL_SCALE_INVALID")
        if not self.minimum_operation.is_finite() or self.minimum_operation < 0:
            raise clearing_error("MINIMUM_OPERATION_INVALID")
        if not 1 <= self.max_iterations <= 100_000:
            raise clearing_error("MAX_ITERATIONS_INVALID")
        if not 3 <= self.max_cycle_length <= 12:
            raise clearing_error("MAX_CYCLE_LENGTH_INVALID")
        if not self.liquidity_order or len(set(self.liquidity_order)) != len(self.liquidity_order):
            raise clearing_error("LIQUIDITY_ORDER_INVALID")
        return self


@dataclass(frozen=True, slots=True)
class SettlementBasis:
    """Signed unit price and accepted quantities for a purchase consideration."""

    source_id: str
    source_version: int
    terms_hash: str
    ordered: Decimal
    unit_price: Decimal
    ceiling: Decimal
    paid: Decimal
    previous: Decimal
    receipts: tuple[tuple[str, Decimal], ...]

    def balance(self, scale: int) -> Decimal:
        with localcontext(prec=CALCULATION_PRECISION):
            amounts = (self.ordered, self.unit_price, self.ceiling, self.paid, self.previous)
            if not all(v.is_finite() for v in amounts) or not all(
                q.is_finite() for _, q in self.receipts
            ):
                raise clearing_error("SETTLEMENT_BASIS_INVALID", 409)
            quantity = sum((q for _, q in self.receipts), Decimal(0))
            value = (quantity * self.unit_price).quantize(
                Decimal(1).scaleb(-scale), rounding=ROUND_DOWN
            )
            if (
                not self.source_id
                or self.source_version < 1
                or not self.terms_hash
                or self.ordered <= 0
                or self.unit_price < 0
                or any(not key or q <= 0 for key, q in self.receipts)
                or len({key for key, _ in self.receipts}) != len(self.receipts)
                or quantity > self.ordered
                or self.unit_price * self.ordered > self.ceiling
                or min(self.paid, self.previous) < 0
                or not self.paid + self.previous <= value <= self.ceiling
            ):
                raise clearing_error("SETTLEMENT_BASIS_INVALID", 409)
            return value - self.paid - self.previous

    def payload(self) -> dict[str, object]:
        return {
            "source_id": self.source_id,
            "source_version": self.source_version,
            "terms_hash": self.terms_hash,
            "ordered": decimal_string(self.ordered),
            "unit_price": decimal_string(self.unit_price),
            "ceiling": decimal_string(self.ceiling),
            "paid": decimal_string(self.paid),
            "previous": decimal_string(self.previous),
            "receipts": [[key, decimal_string(q)] for key, q in self.receipts],
        }


@dataclass(frozen=True, slots=True)
class ClearingInputEntry:
    obligation_id: str
    debtor_member_id: str
    creditor_member_id: str
    unit_id: str
    amount: Decimal
    obligation_version: int
    liquidity_class: str
    eligible: bool = True
    exclusion_reason: str | None = None
    disputed: bool = False
    frozen: bool = False
    risk_limit: Decimal | None = None
    settlement_basis: SettlementBasis | None = None
    partial_allowed: bool = True


@dataclass(frozen=True, slots=True)
class ClearingInput:
    cycle_id: str
    entries: tuple[ClearingInputEntry, ...]


@dataclass(frozen=True, slots=True)
class ClearingAllocation:
    path_kind: str
    path_index: int
    amount: Decimal
    member_path: tuple[str, ...]
    obligation_path: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ClearingEntryResult:
    obligation_id: str
    debtor_member_id: str
    creditor_member_id: str
    unit_id: str
    obligation_version: int
    amount_before: Decimal
    cleared_amount: Decimal
    amount_after: Decimal
    inclusion_status: str
    exclusion_reason: str | None
    allocations: tuple[ClearingAllocation, ...]


@dataclass(frozen=True, slots=True)
class ClearingResult:
    algorithm_id: str
    algorithm_version: str
    input_hash: str
    parameters_hash: str
    result_hash: str
    entries: tuple[ClearingEntryResult, ...]
    allocations: tuple[ClearingAllocation, ...]
    total_before: Decimal
    total_cleared: Decimal
    total_after: Decimal
    iteration_count: int
    warnings: tuple[str, ...]

    def payload(self) -> dict[str, object]:
        return {
            "algorithm_id": self.algorithm_id,
            "algorithm_version": self.algorithm_version,
            "input_hash": self.input_hash,
            "parameters_hash": self.parameters_hash,
            "entries": [_result_entry_payload(item) for item in self.entries],
            "allocations": [_allocation_payload(item) for item in self.allocations],
            "totals": {
                "before": decimal_string(self.total_before),
                "cleared": decimal_string(self.total_cleared),
                "after": decimal_string(self.total_after),
            },
            "iteration_count": self.iteration_count,
            "warnings": list(self.warnings),
        }


def calculate_clearing(
    clearing_input: ClearingInput, policy: ClearingPolicyParameters
) -> ClearingResult:
    """Produce a new plan. Historical plans can only be reproduced for audit."""
    policy.validate()
    if policy.algorithm_version != ALGORITHM_VERSION:
        raise clearing_error("ALGORITHM_VERSION_RETIRED", 409)
    with localcontext(prec=CALCULATION_PRECISION):
        return _calculate(clearing_input, policy)


def replay_clearing(
    clearing_input: ClearingInput, policy: ClearingPolicyParameters
) -> ClearingResult:
    """Reconstruct an existing result. Reproducibility alone does not establish validity."""
    if policy.validate().algorithm_version == LEGACY_VERSION:
        with localcontext(prec=28):
            return _calculate(clearing_input, policy)
    return calculate_clearing(clearing_input, policy)


def _calculate(clearing_input: ClearingInput, policy: ClearingPolicyParameters) -> ClearingResult:
    legacy = policy.algorithm_version == LEGACY_VERSION
    entries = order_clearing_entries(clearing_input.entries, policy)
    _validate_entries(entries)
    input_payload = clearing_input_payload(clearing_input.cycle_id, entries)
    parameters_payload = policy_parameters_payload(policy)
    input_hash = payload_hash(input_payload)
    parameters_hash = payload_hash(parameters_payload)
    quantum = Decimal(1).scaleb(-policy.decimal_scale)

    available: dict[str, Decimal] = {}
    reasons: dict[str, str | None] = {}
    warnings: set[str] = set()
    by_id = {item.obligation_id: item for item in entries}
    entry_allocations: dict[str, list[ClearingAllocation]] = {
        item.obligation_id: [] for item in entries
    }

    for item in entries:
        if item.settlement_basis and item.amount != item.settlement_basis.balance(
            policy.decimal_scale
        ):
            raise clearing_error("SETTLEMENT_BASIS_INVALID", 409)
        reason = _exclusion_reason(item)
        reasons[item.obligation_id] = reason
        if reason is not None:
            available[item.obligation_id] = Decimal(0)
            continue
        limit = item.amount if item.risk_limit is None else min(item.amount, item.risk_limit)
        if limit <= 0:
            available[item.obligation_id] = Decimal(0)
            reasons[item.obligation_id] = "RISK_LIMIT_ZERO"
            continue
        if not item.partial_allowed and (
            limit < item.amount or _rounded_operation(limit, policy, quantum) != item.amount
        ):
            available[item.obligation_id] = Decimal(0)
            reasons[item.obligation_id] = "FULL_SETTLEMENT_REQUIRED"
            continue
        if limit < item.amount:
            warnings.add("RISK_LIMIT_APPLIED")
        available[item.obligation_id] = limit

    initial_capacity = available.copy()
    allocations: list[ClearingAllocation] = []
    iteration_count = 0
    grouped: dict[str, list[ClearingInputEntry]] = {}
    for item in entries:
        grouped.setdefault(item.unit_id, []).append(item)

    for unit_id in sorted(grouped):
        unit_entries = grouped[unit_id]
        iteration_count = _apply_bilateral(
            unit_entries,
            available,
            allocations,
            entry_allocations,
            policy,
            quantum,
            iteration_count,
        )
        iteration_count = _apply_cycles(
            unit_entries,
            by_id,
            available,
            allocations,
            entry_allocations,
            policy,
            quantum,
            iteration_count,
        )
        if iteration_count >= policy.max_iterations:
            warnings.add("ITERATION_LIMIT_REACHED")

    result_entries: list[ClearingEntryResult] = []
    for item in entries:
        key = item.obligation_id
        if legacy:
            # Keep the original byte representation, including its exclusion bug, for audit.
            cleared = max(
                Decimal(0),
                item.amount - (available[key] + max(Decimal(0), item.amount - _entry_limit(item))),
            )
        else:
            cleared = sum((a.amount for a in entry_allocations[key]), Decimal(0))
            if cleared != initial_capacity[key] - available[key] or not (
                0 <= cleared <= initial_capacity[key] <= item.amount
            ):
                raise clearing_error("CLEARING_ALLOCATION_MISMATCH", 409)
        reason = reasons[item.obligation_id]
        if reason is None and cleared == 0:
            reason = "NO_OFFSETTING_POSITION"
        result_entries.append(
            ClearingEntryResult(
                obligation_id=item.obligation_id,
                debtor_member_id=item.debtor_member_id,
                creditor_member_id=item.creditor_member_id,
                unit_id=item.unit_id,
                obligation_version=item.obligation_version,
                amount_before=item.amount,
                cleared_amount=cleared,
                amount_after=item.amount - cleared,
                inclusion_status="EXCLUDED" if reasons[item.obligation_id] else "INCLUDED",
                exclusion_reason=reason,
                allocations=tuple(entry_allocations[item.obligation_id]),
            )
        )

    total_before = sum((item.amount_before for item in result_entries), Decimal(0))
    total_cleared = sum((item.cleared_amount for item in result_entries), Decimal(0))
    total_after = total_before - total_cleared
    provisional = ClearingResult(
        algorithm_id=policy.algorithm_id,
        algorithm_version=policy.algorithm_version,
        input_hash=input_hash,
        parameters_hash=parameters_hash,
        result_hash="",
        entries=tuple(result_entries),
        allocations=tuple(allocations),
        total_before=total_before,
        total_cleared=total_cleared,
        total_after=total_after,
        iteration_count=iteration_count,
        warnings=tuple(sorted(warnings)),
    )
    return ClearingResult(
        **{
            **{field: getattr(provisional, field) for field in provisional.__slots__},
            "result_hash": payload_hash(provisional.payload()),
        }
    )


def clearing_input_payload(
    cycle_id: str, entries: tuple[ClearingInputEntry, ...] | list[ClearingInputEntry]
) -> dict[str, object]:
    return {
        "cycle_id": cycle_id,
        "entries": [
            {
                "obligation_id": item.obligation_id,
                "debtor_member_id": item.debtor_member_id,
                "creditor_member_id": item.creditor_member_id,
                "unit_id": item.unit_id,
                "amount": decimal_string(item.amount),
                "obligation_version": item.obligation_version,
                "liquidity_class": item.liquidity_class,
                "eligible": item.eligible,
                "exclusion_reason": item.exclusion_reason,
                "disputed": item.disputed,
                "frozen": item.frozen,
                "risk_limit": decimal_string(item.risk_limit)
                if item.risk_limit is not None
                else None,
                **(
                    {"settlement_basis": item.settlement_basis.payload()}
                    if item.settlement_basis
                    else {}
                ),
                **({} if item.partial_allowed else {"partial_allowed": False}),
            }
            for item in entries
        ],
    }


def policy_parameters_payload(policy: ClearingPolicyParameters) -> dict[str, object]:
    return {
        "policy_version": policy.policy_version,
        "algorithm_id": policy.algorithm_id,
        "algorithm_version": policy.algorithm_version,
        "decimal_scale": policy.decimal_scale,
        "rounding_mode": policy.rounding_mode.value,
        "minimum_operation": decimal_string(policy.minimum_operation),
        "max_iterations": policy.max_iterations,
        "max_cycle_length": policy.max_cycle_length,
        "liquidity_order": list(policy.liquidity_order),
    }


def decimal_string(value: Decimal) -> str:
    fixed = format(value, "f")
    if "." in fixed:
        fixed = fixed.rstrip("0").rstrip(".")
    return fixed or "0"


def clearing_error(code: str, status_code: int = 422) -> DomainError:
    return DomainError(
        code=code,
        message_key=f"errors.clearing.{code.lower()}",
        status_code=status_code,
    )


def order_clearing_entries(
    entries: tuple[ClearingInputEntry, ...], policy: ClearingPolicyParameters
) -> tuple[ClearingInputEntry, ...]:
    priority = {value: index for index, value in enumerate(policy.liquidity_order)}
    return tuple(
        sorted(
            entries,
            key=lambda item: (
                item.unit_id,
                priority.get(item.liquidity_class, len(priority)),
                item.debtor_member_id,
                item.creditor_member_id,
                item.obligation_id,
            ),
        )
    )


def _validate_entries(entries: tuple[ClearingInputEntry, ...]) -> None:
    identifiers: set[str] = set()
    for item in entries:
        if item.obligation_id in identifiers:
            raise clearing_error("DUPLICATE_OBLIGATION")
        identifiers.add(item.obligation_id)
        if (
            not item.amount.is_finite()
            or item.amount < 0
            or (item.amount == 0 and (item.eligible or not item.exclusion_reason))
            or item.obligation_version < 1
        ):
            raise clearing_error("INPUT_ENTRY_INVALID")
        if item.risk_limit is not None and (not item.risk_limit.is_finite() or item.risk_limit < 0):
            raise clearing_error("RISK_LIMIT_INVALID")


def _exclusion_reason(item: ClearingInputEntry) -> str | None:
    if item.exclusion_reason:
        return item.exclusion_reason
    if not item.eligible:
        return "NOT_ELIGIBLE"
    if item.debtor_member_id == item.creditor_member_id:
        return "SELF_OBLIGATION"
    if item.disputed:
        return "DISPUTED"
    if item.frozen:
        return "FROZEN"
    return None


def _entry_limit(item: ClearingInputEntry) -> Decimal:
    if item.risk_limit is None:
        return item.amount
    return min(item.amount, max(Decimal(0), item.risk_limit))


def _rounded_operation(
    value: Decimal, policy: ClearingPolicyParameters, quantum: Decimal
) -> Decimal:
    rounding = ROUND_DOWN if policy.rounding_mode is RoundingMode.DOWN else ROUND_HALF_EVEN
    rounded = value.quantize(quantum, rounding=rounding)
    if rounded > value:
        rounded = value.quantize(quantum, rounding=ROUND_DOWN)
    if rounded < policy.minimum_operation:
        return Decimal(0)
    return rounded


def _apply_bilateral(
    entries: list[ClearingInputEntry],
    available: dict[str, Decimal],
    allocations: list[ClearingAllocation],
    entry_allocations: dict[str, list[ClearingAllocation]],
    policy: ClearingPolicyParameters,
    quantum: Decimal,
    iteration_count: int,
) -> int:
    directions: dict[tuple[str, str], list[str]] = {}
    indivisible = {item.obligation_id for item in entries if not item.partial_allowed}
    legacy = policy.algorithm_version == LEGACY_VERSION
    threshold = (
        policy.minimum_operation
        if legacy
        else max(quantum, policy.minimum_operation.quantize(quantum, rounding=ROUND_UP))
    )
    for item in entries:
        if available[item.obligation_id] > 0 and (
            legacy or available[item.obligation_id] >= threshold
        ):
            directions.setdefault((item.debtor_member_id, item.creditor_member_id), []).append(
                item.obligation_id
            )
    if legacy:
        for ids in directions.values():
            ids.sort()
    pairs = sorted({tuple(sorted(pair)) for pair in directions if pair[0] != pair[1]})
    for left, right in pairs:
        forward = directions.get((left, right), [])
        reverse = directions.get((right, left), [])
        fi = ri = 0
        while fi < len(forward) and ri < len(reverse):
            if iteration_count >= policy.max_iterations:
                return iteration_count
            first, second = forward[fi], reverse[ri]
            amount = _rounded_operation(min(available[first], available[second]), policy, quantum)
            if amount <= 0:
                break
            if first in indivisible and amount != available[first]:
                ri += 1
                continue
            if second in indivisible and amount != available[second]:
                fi += 1
                continue
            allocation = ClearingAllocation(
                path_kind="BILATERAL",
                path_index=len(allocations) + 1,
                amount=amount,
                member_path=(left, right, left),
                obligation_path=(first, second),
            )
            allocations.append(allocation)
            entry_allocations[first].append(allocation)
            entry_allocations[second].append(allocation)
            available[first] -= amount
            available[second] -= amount
            iteration_count += 1
            if available[first] < threshold:
                fi += 1
            if available[second] < threshold:
                ri += 1
    return iteration_count


def _cycle_candidates(
    entries: list[ClearingInputEntry],
    available: dict[str, Decimal],
    threshold: Decimal,
) -> tuple[str, ...]:
    """Peel sources and sinks once after bilateral netting, preserving edge order."""
    outgoing: dict[str, set[str]] = defaultdict(set)
    incoming: dict[str, set[str]] = defaultdict(set)
    for item in entries:
        if available[item.obligation_id] >= threshold:
            outgoing[item.debtor_member_id].add(item.creditor_member_id)
            incoming[item.creditor_member_id].add(item.debtor_member_id)

    # A cycle needs both directions at every vertex. Balances can only decrease,
    # so a vertex removed here can never become part of a later cycle.
    pending = list(outgoing.keys() ^ incoming.keys())
    while pending:
        member = pending.pop()
        for previous in incoming.pop(member, ()):
            outgoing[previous].remove(member)
            if not outgoing[previous]:
                pending.append(previous)
        for target in outgoing.pop(member, ()):
            incoming[target].remove(member)
            if not incoming[target]:
                pending.append(target)

    # Keep parallel obligations separate, including their priority and divisibility.
    return tuple(
        item.obligation_id
        for item in entries
        if available[item.obligation_id] >= threshold
        and item.debtor_member_id in outgoing
        and item.creditor_member_id in incoming
    )


def _apply_cycles(
    entries: list[ClearingInputEntry],
    by_id: dict[str, ClearingInputEntry],
    available: dict[str, Decimal],
    allocations: list[ClearingAllocation],
    entry_allocations: dict[str, list[ClearingAllocation]],
    policy: ClearingPolicyParameters,
    quantum: Decimal,
    iteration_count: int,
) -> int:
    if policy.algorithm_version == LEGACY_VERSION:
        unit_ids = tuple(sorted(item.obligation_id for item in entries))
    else:
        threshold = max(quantum, policy.minimum_operation.quantize(quantum, rounding=ROUND_UP))
        unit_ids = _cycle_candidates(entries, available, threshold)
    while unit_ids and iteration_count < policy.max_iterations:
        cycle = _first_cycle(unit_ids, by_id, available, policy)
        if cycle is None:
            break
        obligation_path, member_path = cycle
        amount = _rounded_operation(
            min(available[obligation_id] for obligation_id in obligation_path),
            policy,
            quantum,
        )
        if amount <= 0:
            break
        allocation = ClearingAllocation(
            path_kind="CYCLE",
            path_index=len(allocations) + 1,
            amount=amount,
            member_path=member_path,
            obligation_path=obligation_path,
        )
        allocations.append(allocation)
        for obligation_id in obligation_path:
            available[obligation_id] -= amount
            entry_allocations[obligation_id].append(allocation)
        iteration_count += 1
    return iteration_count


def _first_cycle(
    unit_ids: tuple[str, ...],
    by_id: dict[str, ClearingInputEntry],
    available: dict[str, Decimal],
    policy: ClearingPolicyParameters,
) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    adjacency: dict[str, list[tuple[str, str]]] = {}
    legacy = policy.algorithm_version == LEGACY_VERSION
    quantum = Decimal(1).scaleb(-policy.decimal_scale)
    threshold = (
        policy.minimum_operation
        if legacy
        else max(quantum, policy.minimum_operation.quantize(quantum, rounding=ROUND_UP))
    )
    for obligation_id in unit_ids:
        item = by_id[obligation_id]
        if available[obligation_id] < threshold or available[obligation_id] <= 0:
            continue
        adjacency.setdefault(item.debtor_member_id, []).append(
            (item.creditor_member_id, obligation_id)
        )
    if legacy:
        for edges in adjacency.values():
            edges.sort()

    def search(
        start: str,
        current: str,
        members: tuple[str, ...],
        obligations: tuple[str, ...],
    ) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
        for target, obligation_id in adjacency.get(current, []):
            if target == start and len(members) >= 3:
                path = (*obligations, obligation_id)
                used = _rounded_operation(min(available[k] for k in path), policy, quantum)
                if any(not by_id[k].partial_allowed and used != by_id[k].amount for k in path):
                    continue
                return path, (*members, start)
            if target in members or len(members) >= policy.max_cycle_length:
                continue
            found = search(
                start,
                target,
                (*members, target),
                (*obligations, obligation_id),
            )
            if found is not None:
                return found
        return None

    for start in sorted(adjacency):
        found = search(start, start, (start,), ())
        if found is not None:
            return found
    return None


def _allocation_payload(item: ClearingAllocation) -> dict[str, object]:
    return {
        "path_kind": item.path_kind,
        "path_index": item.path_index,
        "amount": decimal_string(item.amount),
        "member_path": list(item.member_path),
        "obligation_path": list(item.obligation_path),
    }


def _result_entry_payload(item: ClearingEntryResult) -> dict[str, object]:
    return {
        "obligation_id": item.obligation_id,
        "debtor_member_id": item.debtor_member_id,
        "creditor_member_id": item.creditor_member_id,
        "unit_id": item.unit_id,
        "obligation_version": item.obligation_version,
        "amount_before": decimal_string(item.amount_before),
        "cleared_amount": decimal_string(item.cleared_amount),
        "amount_after": decimal_string(item.amount_after),
        "inclusion_status": item.inclusion_status,
        "exclusion_reason": item.exclusion_reason,
        "allocations": [_allocation_payload(value) for value in item.allocations],
    }
