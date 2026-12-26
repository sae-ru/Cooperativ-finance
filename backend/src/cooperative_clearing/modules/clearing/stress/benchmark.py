"""Quality and load controls for the integer, single-unit synthetic book."""

from collections import Counter
from decimal import Decimal
from itertools import permutations
from time import perf_counter

from cooperative_clearing.modules.clearing.domain.engine import (
    ALGORITHM_VERSION,
    ClearingInput,
    ClearingInputEntry,
    ClearingPolicyParameters,
    ClearingResult,
    RoundingMode,
    calculate_clearing,
)
from cooperative_clearing.modules.clearing.domain.invariants import verify_allocations
from cooperative_clearing.modules.journal.domain.crypto import payload_hash

UNIT = "SIM"
POLICY = ClearingPolicyParameters(
    policy_version=1,
    algorithm_id="LOCAL_NETTING",
    algorithm_version=ALGORITHM_VERSION,
    decimal_scale=0,
    rounding_mode=RoundingMode.DOWN,
    minimum_operation=Decimal(1),
    max_iterations=100_000,
    max_cycle_length=4,
)


def entry(
    key: str,
    buyer: str,
    vendor: str,
    amount: int,
    *,
    frozen: bool = False,
    cap: int | None = None,
    version: int = 1,
) -> ClearingInputEntry:
    return ClearingInputEntry(
        key,
        buyer,
        vendor,
        UNIT,
        Decimal(amount),
        version,
        "B",
        frozen=frozen,
        risk_limit=None if cap is None else Decimal(cap),
    )


def checked_plan(source: ClearingInput) -> ClearingResult:
    result = calculate_clearing(source, POLICY)
    verify_allocations(source, POLICY, result)
    if "ITERATION_LIMIT_REACHED" in result.warnings:
        raise ArithmeticError("Truncated simulation")
    return result


def exhaustive() -> dict[str, object]:
    """Oracle via balanced subsets, independent of paths, ordering and engine search."""
    arcs = tuple(permutations("ABCD", 2))
    edges = tuple(entry(a + b, a, b, 1) for a, b in arcs)
    size = 1 << len(arcs)
    # Each balanced subset decomposes into simple cycles of length 2..4.
    # The subset maximum transform propagates feasible values to every superset.
    best = [0] * size
    for mask in range(size):
        balance = dict.fromkeys("ABCD", 0)
        for bit, (a, b) in enumerate(arcs):
            if mask & (1 << bit):
                balance[a] -= 1
                balance[b] += 1
        if not any(balance.values()):
            best[mask] = mask
    for bit in range(len(arcs)):
        for mask in range(size):
            smaller = best[mask & ~(1 << bit)]
            if smaller.bit_count() > best[mask].bit_count():
                best[mask] = smaller

    def subset(mask: int) -> tuple[ClearingInputEntry, ...]:
        return tuple(e for bit, e in enumerate(edges) if mask & (1 << bit))

    gaps: Counter[int] = Counter()
    hashes = []
    example: dict[str, object] = {}
    actual = optimum = 0
    for mask, witness in enumerate(best):
        source = ClearingInput("graph-" + str(mask), subset(mask))
        plan = checked_plan(source)
        hashes.append(plan.result_hash)
        actual += int(plan.total_cleared)
        optimum += witness.bit_count()
        gap = witness.bit_count() - int(plan.total_cleared)
        if gap < 0:
            raise ArithmeticError("Volume exceeds independent maximum")
        gaps[gap] += 1
        if gap and not example:
            example = {
                "edges": [e.obligation_id for e in source.entries],
                "selected": [r.obligation_id for r in plan.entries if r.cleared_amount],
                "optimum": [e.obligation_id for e in subset(witness)],
            }
    return {
        "networks": size,
        "suboptimal": size - gaps[0],
        "volume": actual,
        "maximum": optimum,
        "gap_counts": {str(k): v for k, v in sorted(gaps.items())},
        "example": example,
        "results_hash": payload_hash(hashes),
    }


def load_book() -> ClearingInput:
    """6,000 bilateral legs, 3,000 triangle legs and 1,000 one-way claims."""
    edges: list[ClearingInputEntry] = []

    def add(a: int, b: int) -> None:
        edges.append(entry(f"load-{len(edges):05}", f"M{a:03}", f"M{b:03}", 10))

    for i in range(3000):
        left = 2 * (i % 50)
        add(left, left + 1)
        add(left + 1, left)
    for i in range(1000):
        first = 100 + 3 * (i % 30)
        add(first, first + 1)
        add(first + 1, first + 2)
        add(first + 2, first)
        add(190 + i % 5, 195 + i % 5)
    return ClearingInput("load-10000", tuple(edges))


def one_way_book() -> ClearingInput:
    # Five layers with 40 members each. Every edge leads to the next layer.
    edges = []
    for i in range(10_000):
        layer = (i // 1600) % 4
        start, end = layer * 40, (layer + 1) * 40
        edges.append(entry(f"L{i:05}", f"M{start + i // 40 % 40:03}", f"M{end + i % 40:03}", 10))
    return ClearingInput("one-way-10000", tuple(edges))


def load_test(*, one_way: bool = False) -> dict[str, object]:
    source = one_way_book() if one_way else load_book()
    start = perf_counter()
    plan = checked_plan(source)
    elapsed = perf_counter() - start
    replay = checked_plan(ClearingInput(source.cycle_id, source.entries[::-1]))
    expected = 0 if one_way else 90_000
    if plan != replay or plan.total_cleared != expected or plan.total_after != 100_000 - expected:
        raise ArithmeticError("Load control failed")
    return {
        "rows": len(source.entries),
        "cleared": int(plan.total_cleared),
        "residual": int(plan.total_after),
        "allocations": plan.iteration_count,
        "result_hash": plan.result_hash,
        "reversed_input_matches": True,
        "calculate_and_verify_ms": round(1000 * elapsed, 2),
    }
