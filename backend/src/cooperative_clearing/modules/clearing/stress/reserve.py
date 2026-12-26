"""Simultaneous failure of stable trading circles connected by actual orders."""

from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TypedDict

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.clearing.stress.liquidity import LIMIT, _admit, order_book
from cooperative_clearing.modules.clearing.stress.market import FIRST_SHOCK, Offer
from cooperative_clearing.modules.risk.domain.liquidity import liquidity_lines
from cooperative_clearing.modules.risk.domain.reserve import (
    ReserveRules,
    ReserveTrial,
    related_components,
    reserve_trial,
)


class JointCase(TypedDict):
    stopped: list[str]
    direct: int
    without: int
    limited: int
    larger_fund: int
    relaxed_caps: int
    full: int
    need: int
    allocated: int
    affected_before: int
    affected_after: int


@dataclass(frozen=True)
class Portfolio:
    book: list[Payment]
    active: set[str]
    groups: dict[str, str]
    opening: dict[str, Decimal]
    pairs: list[tuple[str, ...]]


def portfolio(tape: list[list[Offer]], start_week: int = FIRST_SHOCK) -> Portfolio:
    existing, orders = order_book(tape, start_week)
    book, _ = _admit(existing, orders, None)
    gross: Counter[str] = Counter()
    for p in book:
        gross[p.payer] += int(p.amount)
    active = set(gross)
    # Only the stable ring edges are affiliations. Flexible orders link distinct rings.
    groups = related_components(
        (o.buyer, o.supplier) for o in tape[0][: 2 * len(active)] if o.alternative is None
    )
    pairs = sorted(
        {
            tuple(sorted((groups[p.payer], groups[p.recipient])))
            for p in book
            if groups[p.payer] != groups[p.recipient]
        }
    )
    lines = liquidity_lines(
        book,
        {m: Decimal(n) for m, n in gross.items()},
        {},
        debt_limit=LIMIT,
        weight_bps=2500,
        scale=0,
    )
    opening = {m.member_id: m.stressed for m in lines}
    return Portfolio(book, active, groups, opening, pairs)


def compare_reserve(tape: list[list[Offer]]) -> dict[str, object]:
    data = portfolio(tape)
    book, active, groups, opening, pairs = (
        data.book,
        data.active,
        data.groups,
        data.opening,
        data.pairs,
    )
    circles: list[tuple[str, ...]] = [(g,) for g in sorted(set(groups.values()))]
    # Illustrative units, never defaults in a cooperative.
    limited = ReserveRules(Decimal(75), Decimal(15), Decimal(30), Decimal(45), 21)
    total = sum(opening.values(), Decimal(0))
    # Vary funding and payout caps independently on the identical calendar.
    larger = replace(limited, target=total + limited.protected_floor)
    relaxed = replace(limited, member_cap=limited.target, group_cap=limited.target)
    full = replace(larger, member_cap=total, group_cap=total)

    def trial(rules: ReserveRules, stopped: set[str]) -> ReserveTrial:
        return reserve_trial(
            book,
            active=active,
            groups=groups,
            stops=stopped,
            rules=rules,
            available=rules.target - rules.protected_floor,
            spent={},
            covered={},
            scale=0,
            opening=opening,
        )

    def compare(scenarios: list[tuple[str, ...]]) -> dict[str, object]:
        results: list[JointCase] = []
        binding: Counter[str] = Counter()
        for selected in scenarios:
            partial = trial(limited, set(selected))
            cash_control = trial(larger, set(selected))
            cap_control = trial(relaxed, set(selected))
            complete = trial(full, set(selected))
            if (
                complete.secondary_after
                or complete.allocated != complete.need
                or any(
                    (r.direct, r.secondary_before, r.need)
                    != (complete.direct, complete.secondary_before, complete.need)
                    for r in (partial, cash_control, cap_control)
                )
                or cap_control.allocated
                != min(partial.need, limited.target - limited.protected_floor)
                or limited.target - partial.allocated < limited.protected_floor
            ):
                raise ArithmeticError("Joint reserve invariants failed")
            binding.update(r.reason for r in partial.grants if r.amount < r.gap)
            results.append(
                {
                    "stopped": partial.stopped,
                    "direct": int(partial.direct),
                    "without": int(partial.secondary_before),
                    "limited": int(partial.secondary_after),
                    "larger_fund": int(cash_control.secondary_after),
                    "relaxed_caps": int(cap_control.secondary_after),
                    "full": int(complete.secondary_after),
                    "need": int(partial.need),
                    "allocated": int(partial.allocated),
                    "affected_before": partial.affected_before,
                    "affected_after": partial.affected_after,
                }
            )
        if not results:
            return {"cases": 0}
        return {
            "cases": len(results),
            "uncovered_lines": dict(sorted(binding.items())),
            "spreading_without": sum(bool(r["without"]) for r in results),
            "spreading_limited": sum(bool(r["limited"]) for r in results),
            "spreading_larger_fund": sum(bool(r["larger_fund"]) for r in results),
            "spreading_relaxed_caps": sum(bool(r["relaxed_caps"]) for r in results),
            "spreading_both_controls": sum(
                bool(r["relaxed_caps"] and r["larger_fund"]) for r in results
            ),
            "worse_limited": sum(r["limited"] > r["without"] for r in results),
            "max_secondary_without": max(r["without"] for r in results),
            "max_secondary_limited": max(r["limited"] for r in results),
            "max_secondary_full": max(r["full"] for r in results),
            "max_need": max(r["need"] for r in results),
            "worst_by_secondary": max(results, key=lambda r: r["without"]),
            "worst_after_support": max(results, key=lambda r: r["limited"]),
        }

    return {
        "model": "joint-default-v1",
        "personal_opening": int(total),
        "target": int(limited.target),
        "floor": int(limited.protected_floor),
        "member_cap": int(limited.member_cap),
        "group_cap": int(limited.group_cap),
        "circles": compare(circles),
        "connected_pairs": compare(pairs),
    }
