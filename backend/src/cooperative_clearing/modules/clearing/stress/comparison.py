"""Compare two allocations on the very same synthetic snapshot, without posting."""

from collections import Counter, defaultdict, deque
from collections.abc import Iterator, Mapping
from dataclasses import replace
from decimal import Decimal
from itertools import pairwise

from cooperative_clearing.modules.clearing.domain.engine import (
    ClearingAllocation,
    ClearingInput,
    ClearingInputEntry,
    ClearingResult,
)
from cooperative_clearing.modules.clearing.domain.invariants import verify_allocations
from cooperative_clearing.modules.clearing.stress.benchmark import POLICY, UNIT

type Pair = tuple[str, str]


def _capacity(row: ClearingInputEntry) -> int:
    # This experiment has one unit, one priority class and divisible integer claims.
    cap = row.amount if row.risk_limit is None else min(row.amount, row.risk_limit)
    if (
        row.unit_id != UNIT
        or row.liquidity_class != "B"
        or not row.partial_allowed
        or cap != int(cap)
        or row.amount != int(row.amount)
    ):
        raise ValueError("Unsupported synthetic book")
    if (
        row.frozen
        or row.disputed
        or not row.eligible
        or row.exclusion_reason
        or row.debtor_member_id == row.creditor_member_id
    ):
        return 0
    return int(cap)


def _cycles(neighbors: Mapping[str, set[str]], path: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    """Enumerate once per directed cycle, starting with its smallest member."""
    for target in sorted(neighbors.get(path[-1], set())):
        if target == path[0] and len(path) > 1:
            yield (*path, target)
        elif target > path[0] and target not in path and len(path) < POLICY.max_cycle_length:
            yield from _cycles(neighbors, (*path, target))


def _candidate(
    source: ClearingInput,
    plan: ClearingResult,
) -> tuple[ClearingResult, dict[str, int]]:
    available = {row.obligation_id: _capacity(row) for row in source.entries}
    capacity = sum(available.values())
    by_pair: dict[Pair, deque[str]] = defaultdict(deque)
    neighbors: dict[str, set[str]] = defaultdict(set)
    for item in sorted(source.entries, key=lambda r: r.obligation_id):
        if available[item.obligation_id]:
            pair = item.debtor_member_id, item.creditor_member_id
            neighbors[pair[0]].add(pair[1])
            by_pair[pair].append(item.obligation_id)

    cycles = [c for m in neighbors for c in _cycles(neighbors, (m,))]
    supported: set[Pair] = set()
    allocations: list[ClearingAllocation] = []
    paths: dict[str, list[ClearingAllocation]] = defaultdict(list)
    for cycle in sorted(cycles, key=lambda c: (-len(c), c)):
        pairs = tuple(pairwise(cycle))
        supported.update(pairs)
        queues = [by_pair[p] for p in pairs]
        while all(queues):
            ids = tuple(q[0] for q in queues)
            amount = min(available[key] for key in ids)
            step = ClearingAllocation(
                "BILATERAL" if len(ids) == 2 else "CYCLE",
                len(allocations) + 1,
                Decimal(amount),
                cycle,
                ids,
            )
            allocations.append(step)
            for queue, key in zip(queues, ids, strict=True):
                paths[key].append(step)
                available[key] -= amount
                if not available[key]:
                    queue.popleft()

    incoming: Counter[str] = Counter()
    outgoing: Counter[str] = Counter()
    results = []
    total = Decimal(0)
    inputs = {e.obligation_id: e for e in source.entries}
    for row in plan.entries:
        key = row.obligation_id
        cap = _capacity(inputs[key])
        if (row.debtor_member_id, row.creditor_member_id) in supported:
            outgoing[row.debtor_member_id] += cap
            incoming[row.creditor_member_id] += cap
        used = Decimal(cap - available[key])
        total += used
        results.append(
            replace(
                row,
                allocations=tuple(paths[key]),
                cleared_amount=used,
                amount_after=row.amount_before - used,
                exclusion_reason=(row.exclusion_reason if not cap else None if used else "UNUSED"),
            )
        )
    # A temporary witness only. Never export an algorithm proof or reuse a result hash.
    witness = replace(
        plan,
        result_hash="",
        entries=tuple(results),
        allocations=tuple(allocations),
        iteration_count=len(allocations),
        total_cleared=total,
        total_after=plan.total_before - total,
    )
    verify_allocations(source, POLICY, witness)
    # In a balanced allocation, outflow at each vertex equals inflow.
    upper = sum(min(outgoing[m], incoming[m]) for m in outgoing)
    best = int(max(total, plan.total_cleared))
    if best > upper:
        raise ArithmeticError("Inconsistent volume bound")
    return witness, {
        "eligible": capacity,
        "without_return_path": capacity - sum(outgoing.values()),
        "upper_bound": upper,
        "best_feasible": best,
        "unavoidable_at_least": capacity - upper,
        "improvement_at_least": best - int(plan.total_cleared),
        "unresolved": upper - best,
    }


def compare(
    source: ClearingInput,
    plan: ClearingResult,
    previous: set[str],
    funds: Mapping[str, int],
) -> dict[str, object]:
    def metrics(result: ClearingResult) -> dict[str, int]:
        claims: Counter[str] = Counter()
        debt: Counter[str] = Counter()
        older = 0
        for row in result.entries:
            remaining = int(row.amount_after)
            claims[row.creditor_member_id] += remaining
            debt[row.debtor_member_id] += remaining
            if row.obligation_id in previous:
                older += remaining
        return {
            "cleared": int(result.total_cleared),
            "remaining": int(result.total_after),
            "prior_remaining": older,
            "largest_claims": max(claims.values(), default=0),
            "funding_gap": sum(max(0, debt[m] - funds[m]) for m in debt),
        }

    alternative, bounds = _candidate(source, plan)
    return {
        "input_hash": plan.input_hash,
        "result_hash": plan.result_hash,
        "engine": metrics(plan),
        "long_cycles_first": metrics(alternative),
        **bounds,
    }
