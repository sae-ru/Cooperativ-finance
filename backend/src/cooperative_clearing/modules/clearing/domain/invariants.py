"""Validate the proposed allocations from source rows, independently of cycle search."""

from collections import defaultdict
from decimal import ROUND_DOWN, Decimal, localcontext

from cooperative_clearing.modules.clearing.domain.engine import (
    CALCULATION_PRECISION,
    ClearingAllocation,
    ClearingInput,
    ClearingInputEntry,
    ClearingPolicyParameters,
    ClearingResult,
    clearing_error,
)


def _check(condition: bool, code: str) -> None:
    if not condition:
        raise clearing_error(code, 409)


def _capacity(source: ClearingInputEntry) -> Decimal:
    if (
        not source.eligible
        or source.disputed
        or source.frozen
        or source.exclusion_reason is not None
        or source.debtor_member_id == source.creditor_member_id
    ):
        return Decimal(0)
    limit = source.risk_limit
    return source.amount if limit is None else min(source.amount, limit)


def verify_allocations(
    source: ClearingInput, policy: ClearingPolicyParameters, result: ClearingResult
) -> None:
    """Check economic validity even if the same engine reproduces an incorrect result."""
    policy.validate()
    inputs = {item.obligation_id: item for item in source.entries}
    _check(
        len(source.entries) == len(inputs) == len(result.entries)
        and {row.obligation_id for row in result.entries} == inputs.keys()
        and policy.algorithm_id == result.algorithm_id
        and policy.algorithm_version == result.algorithm_version,
        "CLEARING_SOURCE_MISMATCH",
    )
    _check(
        result.iteration_count == len(result.allocations) <= policy.max_iterations,
        "CLEARING_ITERATION_MISMATCH",
    )
    with localcontext(prec=CALCULATION_PRECISION):
        quantum = Decimal(1).scaleb(-policy.decimal_scale)
        paths: dict[str, list[ClearingAllocation]] = defaultdict(list)
        for index, allocation in enumerate(result.allocations, start=1):
            keys = allocation.obligation_path
            members = allocation.member_path
            size = len(keys)
            amount = allocation.amount
            _check(
                allocation.path_index == index
                and allocation.path_kind == ("BILATERAL" if size == 2 else "CYCLE")
                and 2 <= size <= policy.max_cycle_length
                and len(members) == size + 1
                and members[0] == members[-1]
                and len(set(members[:-1])) == size
                and len(set(keys)) == size
                and all(k in inputs for k in keys)
                and len({inputs[k].unit_id for k in keys}) == 1
                and amount.is_finite()
                and amount >= max(quantum, policy.minimum_operation)
                and amount == amount.quantize(quantum, rounding=ROUND_DOWN),
                "CLEARING_PATH_INVALID",
            )
            for i, key in enumerate(keys):
                item = inputs[key]
                _check(
                    item.debtor_member_id == members[i]
                    and item.creditor_member_id == members[i + 1],
                    "CLEARING_PATH_INVALID",
                )
                paths[key].append(allocation)

        net: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        seen_receipts: set[str] = set()
        seen_sources: set[str] = set()
        before = cleared = after = Decimal(0)
        for row in result.entries:
            key = row.obligation_id
            item = inputs[key]
            basis = item.settlement_basis
            if basis is not None:
                # Check the cumulative value by an interval, without calling balance().
                quantity = sum((q for _, q in basis.receipts), Decimal(0))
                recognized = item.amount + basis.paid + basis.previous
                receipt_ids = {event for event, _ in basis.receipts}
                _check(
                    basis.source_id not in seen_sources
                    and len(receipt_ids) == len(basis.receipts)
                    and not seen_receipts.intersection(receipt_ids)
                    and all(q > 0 for _, q in basis.receipts)
                    and 0 <= quantity <= basis.ordered
                    and 0 <= recognized <= basis.ceiling
                    and recognized <= quantity * basis.unit_price < recognized + quantum,
                    "SETTLEMENT_BASIS_INVALID",
                )
                seen_receipts.update(receipt_ids)
                seen_sources.add(basis.source_id)
            _check(
                item.debtor_member_id == row.debtor_member_id
                and item.creditor_member_id == row.creditor_member_id
                and item.unit_id == row.unit_id
                and item.obligation_version == row.obligation_version
                and item.amount == row.amount_before,
                "CLEARING_SOURCE_MISMATCH",
            )
            cap = _capacity(item)
            if not item.partial_allowed and (
                cap < item.amount or cap < policy.minimum_operation or cap % quantum
            ):
                cap = Decimal(0)
            _check(
                row.inclusion_status == ("INCLUDED" if cap > 0 else "EXCLUDED")
                and (cap > 0 or (not paths[key] and bool(row.exclusion_reason))),
                "CLEARING_ELIGIBILITY_MISMATCH",
            )
            used = sum((path.amount for path in paths[key]), Decimal(0))
            _check(
                tuple(paths[key]) == row.allocations
                and used == row.cleared_amount
                and 0 <= used <= cap <= item.amount
                and (item.partial_allowed or used in (0, item.amount))
                and row.amount_after + used == item.amount,
                "CLEARING_ALLOCATION_MISMATCH",
            )
            net[item.debtor_member_id, item.unit_id] -= used
            net[item.creditor_member_id, item.unit_id] += used
            before += row.amount_before
            cleared += used
            after += row.amount_after
        _check(all(v == 0 for v in net.values()), "CLEARING_MEMBER_IMBALANCE")
        _check(
            (before, cleared, after)
            == (result.total_before, result.total_cleared, result.total_after),
            "CLEARING_TOTALS_MISMATCH",
        )
