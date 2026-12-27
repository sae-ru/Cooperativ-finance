"""Run a matched cash-only ledger for every synthetic netting scenario."""

from collections import Counter
from dataclasses import asdict, dataclass
from time import perf_counter

from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.domain.engine import policy_parameters_payload
from cooperative_clearing.modules.clearing.stress.benchmark import (
    POLICY,
    UNIT,
    checked_plan,
    exhaustive,
    load_test,
)
from cooperative_clearing.modules.clearing.stress.chain import compare_chains
from cooperative_clearing.modules.clearing.stress.comparison import compare
from cooperative_clearing.modules.clearing.stress.continuity import compare_continuity
from cooperative_clearing.modules.clearing.stress.coverage import stress_coverage
from cooperative_clearing.modules.clearing.stress.cycle import compare_cycles
from cooperative_clearing.modules.clearing.stress.demand import compare_demand
from cooperative_clearing.modules.clearing.stress.dependencies import compare_dependencies
from cooperative_clearing.modules.clearing.stress.distress import compare_distress
from cooperative_clearing.modules.clearing.stress.insurance import (
    Experiment,
    SeriesReport,
    simulate,
)
from cooperative_clearing.modules.clearing.stress.joint import (
    JointExperiment,
    JointReport,
    compare_joint,
)
from cooperative_clearing.modules.clearing.stress.ledger import Ledger
from cooperative_clearing.modules.clearing.stress.liquidity import compare_liquidity
from cooperative_clearing.modules.clearing.stress.market import (
    CATEGORIES,
    FIRST_SHOCK,
    LAST_SHOCK,
    OPENING_CASH,
    Offer,
    Scenario,
    generate,
    scenarios,
)
from cooperative_clearing.modules.clearing.stress.premiums import (
    PremiumExperiment,
    PremiumReport,
    compare_premiums,
)
from cooperative_clearing.modules.clearing.stress.production import compare_production
from cooperative_clearing.modules.clearing.stress.recovery import compare_recovery
from cooperative_clearing.modules.clearing.stress.reserve import compare_reserve
from cooperative_clearing.modules.clearing.stress.resilience import compare_resilience
from cooperative_clearing.modules.clearing.stress.restart import compare_restarts
from cooperative_clearing.modules.journal.domain.crypto import payload_hash


@dataclass(frozen=True, slots=True)
class Week:
    week: int
    accepted: int
    rejected: int
    cleared: int
    paid: int
    arrears: int
    blocked: int
    funding_gap: int
    cash_only_gap: int
    late_buyers: int
    largest_claims: int
    oldest_weeks: int
    result_hash: str


def _orders(
    proposals: list[Offer],
    case: Scenario,
    categories: dict[str, str],
    book: Ledger,
    stopped: set[str],
) -> list[Offer]:
    debt: Counter[str] = Counter()
    for c in book.open.values():
        debt[c.order.buyer] += c.balance
    accepted = []
    for proposal in proposals:
        active = proposal.week >= FIRST_SHOCK
        order = case.offer(proposal, categories) if active or case.market == "one_way" else proposal
        # The first shock follows that week's deliveries. Never invent a compensating debt.
        if order.week > FIRST_SHOCK and (
            order.buyer in stopped or (case.stop_supplies and order.supplier in stopped)
        ):
            continue
        if (
            active
            and case.debt_limit is not None
            and debt[order.buyer] + order.amount > case.debt_limit
        ):
            continue
        accepted.append(order)
        debt[order.buyer] += order.amount
    return accepted


def _scenario(
    case: Scenario,
    categories: dict[str, str],
    tape: list[list[Offer]],
    ranked: list[str],
    controls: dict[str, list[Counter[str]]],
    comparisons: list[dict[str, object]],
    *,
    details: bool,
    timings: bool,
) -> dict[str, object]:
    book = Ledger(list(categories), case.weekly_income)
    cash = Ledger(list(categories), case.weekly_income)
    exposed = set(ranked[: case.stopped])
    timeline: list[Week] = []
    arrears: list[Counter[str]] = []
    substitutions = 0
    trades: Counter[tuple[str, str, str]] = Counter()
    suppliers: Counter[str] = Counter()
    accepted_ids: list[tuple[str, str, str, int]] = []
    for week, proposals in enumerate(tape, 1):
        stopped = exposed if case.halted(week) else set()
        squeeze = case.squeeze and FIRST_SHOCK <= week <= LAST_SHOCK
        orders = _orders(proposals, case, categories, book, stopped)
        if case.market in {"limited_match", "matched"}:
            original = {o.key: o.supplier for o in proposals}
            substitutions += sum(o.supplier != original[o.key] for o in orders)
        for o in orders:
            trades[o.buyer, o.supplier, o.category] += 1
            suppliers[o.supplier] += o.amount
            accepted_ids.append((o.key, o.buyer, o.supplier, o.amount))
        previous = set(book.open)
        book.admit(orders)
        cash.admit(orders)
        funds = book.budget(squeeze)
        frozen = set() if case.after_clearing and week == FIRST_SHOCK else stopped
        source = book.snapshot(week, frozen, case.offset_limit if week >= FIRST_SHOCK else None)

        start = perf_counter()
        plan = checked_plan(source)
        elapsed = perf_counter() - start
        if case.name == "baseline" and week in (FIRST_SHOCK, FIRST_SHOCK + 1):
            start = perf_counter()
            comparison = compare(source, plan, previous, funds)
            if timings:
                comparison["engine_ms"] = round(elapsed * 1000, 2)
                comparison["alternative_ms"] = round((perf_counter() - start) * 1000, 2)
            comparisons.append({"week": week, **comparison})

        settlement = book.settle(week, funds, stopped, plan)
        twin = cash.settle(week, cash.budget(squeeze), stopped)
        arrears.append(settlement.arrears)
        volume = sum(o.amount for o in orders)
        timeline.append(
            Week(
                week,
                volume,
                sum(o.amount for o in proposals) - volume,
                int(plan.total_cleared),
                settlement.paid,
                settlement.arrears.total(),
                settlement.blocked,
                settlement.funding_gap,
                twin.funding_gap,
                len(settlement.arrears),
                max(settlement.claims.values(), default=0),
                max((week - c.order.week + 1 for c in book.open.values()), default=0),
                plan.result_hash,
            )
        )

    peak = max(timeline, key=lambda w: w.arrears)
    peak_gap = max(timeline, key=lambda w: w.funding_gap)
    summary: dict[str, object] = {
        "name": case.name,
        "contracts": len(accepted_ids),
        "orders_hash": payload_hash(accepted_ids),
        "weeks_hash": payload_hash([asdict(w) for w in timeline]),
        "substitutions": substitutions,
        "repeated": sum(n - 1 for n in trades.values()),
        "largest_supplier": max(suppliers.values()),
        "closed": len(accepted_ids) - len(book.open),
        "closed_only_by_clearing": book.closed_by_clearing,
        "open_partial": sum(c.balance < c.order.amount for c in book.open.values()),
        "ever_late": book.late_contracts,
        "issued": book.issued,
        "declined": sum(w.rejected for w in timeline),
        "cleared": book.cleared,
        "paid": book.paid,
        "end_arrears": timeline[-1].arrears,
        "oldest_weeks": timeline[-1].oldest_weeks,
        "week_10_arrears": timeline[FIRST_SHOCK - 1].arrears,
        "week_10_blocked": timeline[FIRST_SHOCK - 1].blocked,
        "week_13_arrears": timeline[LAST_SHOCK - 1].arrears,
        "week_17_arrears": timeline[LAST_SHOCK + 3].arrears,
        "peak_arrears": peak.arrears,
        "peak_week": peak.week,
        "blocked_at_peak": peak.blocked,
        "largest_claims_at_peak": peak.largest_claims,
        "peak_gap": peak_gap.funding_gap,
        "gap_week": peak_gap.week,
        "cash_only_at_gap_week": peak_gap.cash_only_gap,
        "cash_only_peak_gap": max(w.cash_only_gap for w in timeline),
        "cash_only_end_arrears": cash.issued - cash.paid,
    }
    if case.name in {"baseline", "cash_squeeze"}:
        controls[case.name] = arrears
    if exposed:
        control = "cash_squeeze" if case.squeeze else "baseline"
        paired = list(zip(arrears, controls[control], strict=True))
        new_late = set()
        for observed, normal in paired:
            new_late.update(observed.keys() - normal.keys() - exposed)
        excess = [
            sum(v - normal[m] for m, v in observed.items() if m not in exposed and v > normal[m])
            for observed, normal in paired
        ]
        summary["control"] = control
        summary["stopped_buyers"] = len(exposed)
        summary["other_new_late_buyers"] = len(new_late)
        summary["other_peak_excess"] = max(excess)
        summary["other_end_excess"] = excess[-1]
    if details:
        summary["weekly"] = [asdict(w) for w in timeline]
    return summary


class InvalidStressParameters(ValueError):
    """Out-of-range simulation parameters."""


def run_stress(
    *,
    seed: int = 42,
    members: int = 100,
    weeks: int = 27,
    details: bool = False,
    benchmark: bool = False,
    dependencies: bool = False,
    liquidity: bool = False,
    reserve: bool = False,
    recovery: bool = False,
    distress: bool = False,
    workout: bool = False,
    capacity: bool = False,
    production: bool = False,
    cycle: bool = False,
    chain: bool = False,
    restart: bool = False,
    continuity: bool = False,
    resilience: bool = False,
    loss_coverage: bool = False,
    insurance_months: int | None = None,
    premium_options: dict[str, int] | None = None,
    joint_options: dict[str, int] | None = None,
    coordination_options: dict[str, int] | None = None,
    routing_options: dict[str, int] | None = None,
    sharing_options: dict[str, int] | None = None,
    adaptive_sharing: dict[str, int] | None = None,
    demand_options: dict[str, object] | None = None,
) -> dict[str, object]:
    if not (0 <= seed <= 2**32 - 1 and 50 <= members <= 200 and 27 <= weeks <= 52):
        raise InvalidStressParameters("Expected a uint32 seed, 50..200 members and 27..52 weeks")
    if insurance_months is not None and not 12 <= insurance_months <= 120:
        raise InvalidStressParameters("Expected 12..120 insurance months")

    def parameters(options: dict[str, int]) -> dict[str, object]:
        data: dict[str, object] = {**options, "months": insurance_months or 60, "seed": seed}
        terms: dict[str, object] = {k: data.pop(k) for k in ("cap_bps", "reserve_bps") if k in data}
        if terms:
            data["rules"] = {**Experiment().rules.model_dump(), **terms}
        return data

    try:
        premiums = (
            PremiumExperiment.model_validate(parameters(premium_options))
            if premium_options is not None
            else None
        )
        joint = None
        if (
            joint_options is not None
            or coordination_options is not None
            or routing_options is not None
            or sharing_options is not None
            or adaptive_sharing is not None
            or demand_options is not None
        ):
            values = parameters(joint_options or {})
            if demand_options is not None:
                values["demand"] = demand_options
            if coordination_options is not None:
                values["coordination"] = coordination_options
            if sharing_options is not None or adaptive_sharing is not None:
                sharing: dict[str, object] = dict(sharing_options or {})
                if adaptive_sharing is not None:
                    sharing["adaptive"] = adaptive_sharing
                values["routing"] = {**(routing_options or {}), "sharing": sharing}
            elif routing_options is not None:
                values["routing"] = routing_options
            joint = JointExperiment.model_validate(values)
    except ValueError as exc:
        raise InvalidStressParameters(str(exc)) from exc
    categories, tape = generate(seed, members, weeks)
    purchases: Counter[str] = Counter()
    for orders in tape[: FIRST_SHOCK - 1]:
        for o in orders:
            purchases[o.buyer] += o.amount
    ranked = sorted(categories, key=lambda m: (-purchases[m], m))
    comparisons: list[dict[str, object]] = []
    controls: dict[str, list[Counter[str]]] = {}
    cases = scenarios(members)
    results = [
        _scenario(
            case,
            categories,
            tape,
            ranked,
            controls,
            comparisons,
            details=details,
            timings=benchmark,
        )
        for case in cases
    ]
    report: dict[str, object] = {
        "model": "synthetic-weekly-v1",
        "synthetic_only": True,
        "seed": seed,
        "members": members,
        "weeks": weeks,
        "unit": UNIT,
        "opening_cash": OPENING_CASH,
        "categories": list(CATEGORIES),
        "shock_weeks": [FIRST_SHOCK, LAST_SHOCK],
        "policy": policy_parameters_payload(POLICY),
        "proposals_hash": payload_hash([[asdict(o) for o in batch] for batch in tape]),
        "case_parameters": [asdict(case) for case in cases],
        "scenarios": results,
        "comparisons": comparisons,
    }
    if joint is not None:
        report["joint_crisis"] = TypeAdapter(JointReport).dump_python(
            compare_joint(joint), mode="json"
        )
    if premiums is not None:
        report["insurance_premiums"] = TypeAdapter(PremiumReport).dump_python(
            compare_premiums(premiums), mode="json"
        )
    if insurance_months is not None:
        report["insurance"] = TypeAdapter(SeriesReport).dump_python(
            simulate(Experiment(months=insurance_months, seed=seed)), mode="json"
        )
    if loss_coverage:
        report["loss_coverage"] = stress_coverage(seed, members)
    if production or cycle or chain or restart or continuity or resilience:
        horizon = tape if weeks >= 32 else generate(seed, members, 32)[1]
        if production:
            report["production"] = compare_production(horizon)
        if cycle:
            report["cycle"] = compare_cycles(horizon)
        if chain:
            report["chain"] = compare_chains(horizon)
        if restart:
            report["restart"] = compare_restarts(horizon)
        if continuity:
            report["continuity"] = compare_continuity(horizon)
        if resilience:
            report["resilience"] = compare_resilience(horizon)
    if capacity:
        report["capacity"] = compare_demand(tape)
    if workout:
        report["workout"] = compare_distress(tape, workout=True)
    if distress:
        report["distress"] = compare_distress(tape)
    if recovery:
        report["recovery"] = compare_recovery(tape)
    if reserve:
        report["reserve"] = compare_reserve(tape)
    if dependencies:
        report["dependencies"] = compare_dependencies(tape)
    if liquidity:
        report["liquidity"] = compare_liquidity(tape)
    if benchmark:
        report["exhaustive"] = exhaustive()
        report["load"] = load_test()
        report["one_way_load"] = load_test(one_way=True)
    return report
