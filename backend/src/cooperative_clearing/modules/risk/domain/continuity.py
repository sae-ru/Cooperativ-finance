"""Independent recovery commitments and pre-qualified local replacement paths."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import product

from pydantic import Field

from cooperative_clearing.modules.clearing.domain.early_warning import ZERO, Payment
from cooperative_clearing.modules.risk.domain.acceptance import Acceptance, accept_supply
from cooperative_clearing.modules.risk.domain.chain import Constraint, Party, Stage, allocate
from cooperative_clearing.modules.risk.domain.cycle import (
    CYCLES,
    DAYS,
    ESCROW,
    Bid,
    CyclePeriod,
    Failure,
    Renewal,
    _Book,
    _Trial,
)
from cooperative_clearing.modules.risk.domain.interruption import Shock, apportion
from cooperative_clearing.modules.risk.domain.production import Amount, Code, Input, Positive
from cooperative_clearing.modules.risk.domain.types import risk_error


class Alternative(Input):
    material: Code
    price: Positive
    lead_days: int = Field(strict=True, ge=0, le=84)
    stages: list[Stage] = Field(min_length=1, max_length=3)


class SupplyFailure(Input):
    material: Code
    supplier: Party | None = None
    accepted_bps: int = Field(strict=True, ge=0, lt=10000)


class RepeatFailure(SupplyFailure):
    period: int = Field(strict=True, ge=2, le=CYCLES)


class SupplyOptions(Input):
    fund: dict[Party, Positive] = Field(max_length=24)
    limit: Amount
    outage_days: int = Field(strict=True, ge=0, le=365)
    alternatives: list[Alternative] = Field(max_length=4)

    def members(self) -> set[str]:
        return set(self.fund) | {s.member_id for a in self.alternatives for s in a.stages}

    def check_sources(self, trial: _Trial, bids: tuple[Bid, ...]) -> dict[str, set[str]]:
        chain = trial.terms.chain
        original = chain.sources if chain else {}
        actors = {trial.market.maker, trial.market.carrier, trial.lender, ESCROW}
        if trial.terms.stages:
            actors.update(trial.terms.stages.pledges)
        quantum = Decimal(1).scaleb(-trial.market.scale)
        if (
            bool(self.fund) != bool(self.limit)
            or any(v != v.quantize(quantum) for v in [self.limit, *self.fund.values()])
            or self.members() & actors
            or self.fund.keys() & ({b.buyer for b in bids} | (chain.members() if chain else set()))
        ):
            raise risk_error("CONTINUITY_INVALID")
        direct = {k: {path[0].member_id} for k, path in original.items()}
        for alt in self.alternatives:
            people = {s.member_id for s in alt.stages}
            if (
                alt.material not in original
                or len(people) != len(alt.stages)
                or people & self.fund.keys()
                or alt.stages[0].member_id in direct[alt.material]
                or any(
                    (stage.upstream_price is not None) != (i + 1 < len(alt.stages))
                    for i, stage in enumerate(alt.stages)
                )
            ):
                raise risk_error("CONTINUITY_INVALID")
            direct[alt.material].add(alt.stages[0].member_id)
        return direct


class Continuity(SupplyOptions):
    repeats: list[RepeatFailure] = Field(default_factory=list, max_length=CYCLES - 1)

    def check(self, trial: _Trial, bids: tuple[Bid, ...], shock: Shock) -> None:
        direct = self.check_sources(trial, bids)
        if len({r.period for r in self.repeats}) != len(self.repeats):
            raise risk_error("CONTINUITY_INVALID")
        for r in self.repeats:
            if (
                r.period <= shock.period
                or r.material not in direct
                or (r.supplier and r.supplier not in direct[r.material])
            ):
                raise risk_error("CONTINUITY_INVALID")


@dataclass(frozen=True, slots=True)
class Breakdown:
    period: int
    day: date
    material: str
    supplier: str
    order: Acceptance

    @property
    def key(self) -> str:
        return f"cycle/refund/again/{self.period}"


@dataclass(frozen=True, slots=True)
class Window:
    period: int
    paths: dict[str, list[str]]
    charges: dict[str, Decimal]
    switched: list[str]
    grant: Decimal
    remaining: Decimal
    rejected: dict[str, int]
    checked: int


@dataclass(slots=True)
class ContinuityReport:
    locked: dict[str, Decimal]
    readiness: str = "ready"
    spent: Decimal = ZERO
    remaining: Decimal = ZERO
    contributions: dict[str, Decimal] = field(default_factory=dict)
    windows: list[Window] = field(default_factory=list)
    failures: list[Breakdown] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)

    def release(self, book: _Book, scale: int) -> None:
        self.contributions = apportion(self.spent, self.locked, scale)
        for member, amount in self.locked.items():
            book.cash[member] += amount - self.contributions[member]
        if self.spent + self.remaining != sum(self.locked.values(), ZERO):
            raise risk_error("CYCLE_BALANCE", 409)


def surplus(trial: _Trial, book: _Book, stopped: _Book, index: int) -> dict[str, Decimal]:
    """Minimum future daily balance under a stop. Receipts settle overnight."""
    changes: dict[date, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    start = trial.start + timedelta(days=index * DAYS)
    for p in [*book.unpaid, *(p for rows in trial.calendar[index:] for p in rows)]:
        for day, amount in stopped.flows.get(p.key, []):
            if day >= start:
                changes[day][p.payer] -= amount
                changes[day + timedelta(days=1)][p.recipient] += amount
    available = book.cash.copy()
    current = book.cash.copy()
    for day in sorted(changes):
        for key, value in changes[day].items():
            current[key] += value
            available[key] = min(available[key], current[key])
    return available


def reserve(
    config: Continuity, trial: _Trial, book: _Book, stopped: _Book, index: int
) -> ContinuityReport:
    free = surplus(trial, book, stopped, index)
    locked = {k: min(amount, free[k]) for k, amount in sorted(config.fund.items())}
    for member, amount in locked.items():
        book.cash[member] -= amount
    return ContinuityReport(locked, remaining=sum(locked.values(), ZERO))


PathKey = tuple[tuple[str, str], ...]


def paths(trial: _Trial) -> dict[str, list[str]]:
    chain = trial.terms.chain
    return (
        {k: [s.member_id for s in steps] for k, steps in sorted(chain.sources.items())}
        if chain
        else {}
    )


def path_key(trial: _Trial) -> PathKey:
    return tuple((k, v[0]) for k, v in paths(trial).items())


def routes(trial: _Trial, config: SupplyOptions) -> list[_Trial]:
    """At most 16 combinations for four alternative paths. One job per supplier."""
    chain = trial.terms.chain
    if not chain or not config.alternatives:
        return [trial]
    groups: dict[str, list[Alternative | None]] = {}
    for alt in config.alternatives:
        groups.setdefault(alt.material, [None]).append(alt)
    result = []
    for options in product(*groups.values()):
        sources = chain.sources.copy()
        rules = trial.terms.restock.copy()
        for a in options:
            if a:
                sources[a.material] = a.stages
                rules[a.material] = rules[a.material].model_copy(
                    update={"price": a.price, "lead_days": a.lead_days}
                )
        people = [s.member_id for stages in sources.values() for s in stages]
        if len(set(people)) != len(people):
            continue
        local = chain.model_copy(update={"sources": sources})
        terms = trial.terms.model_copy(update={"chain": local, "restock": rules})
        result.append(replace(trial, terms=terms))
    return sorted(result, key=path_key)


def reroute(trial: _Trial, period: CyclePeriod, bids: tuple[Bid, ...]) -> CyclePeriod | None:
    """Rebuild the regular refill, including a possible change in prepayment date."""
    start = period.through - timedelta(days=DAYS - 1)
    materials = trial.renew(
        {r.code: r.used for r in period.materials},
        {r.code: r.closing for r in period.materials},
        start,
        period.number,
        [b.buyer for b in bids],
    )
    if isinstance(materials, Failure):
        return None
    cost = sum((r.cost for r in materials), ZERO)
    early = sum((r.cost for r in materials if r.ordered == start), ZERO)
    local = allocate(
        trial.terms,
        trial.market.maker,
        start,
        sum((b.quantity for b in bids), ZERO),
        trial.market.scale,
        materials,
        period.outlay + cost,
    )
    if isinstance(local, Constraint):
        return None
    advance, own, draw, _, funding = trial.funding(
        period.outlay + early, trial.advance_cap(bids), trial.opening, early
    )
    return replace(
        period,
        materials=materials,
        restock_cost=cost,
        local=local,
        margin=period.margin + period.restock_cost - cost,
        initial_cost=ZERO,
        advance=advance,
        own=own,
        draw=draw,
        funding=funding,
    )


def refill(
    trial: _Trial, period: CyclePeriod, missing: dict[str, Decimal], start: date
) -> CyclePeriod | None:
    rows: list[Renewal] = []
    for r in period.materials:
        q = missing.get(r.code, ZERO)
        if not q:
            continue
        rule = trial.terms.restock[r.code]
        if q > rule.limit or rule.lead_days >= DAYS:
            return None
        rows.append(
            replace(
                r,
                initial_purchase=ZERO,
                purchased=q,
                ordered=start,
                arrival=start + timedelta(days=rule.lead_days),
                cost=trial.money(q * rule.price),
            )
        )
    cost = sum((r.cost for r in rows), ZERO)
    local = allocate(trial.terms, trial.market.maker, start, ZERO, trial.market.scale, rows, cost)
    if isinstance(local, Constraint):
        return None
    return replace(period, materials=rows, local=local, restock_cost=cost)


def disrupt_again(
    trial: _Trial,
    period: CyclePeriod,
    repeat: SupplyFailure | None,
    rows: list[Payment],
    releases: list[tuple[str, Decimal, date]],
) -> tuple[CyclePeriod, Breakdown | None]:
    if not repeat or not any(r.code == repeat.material and r.cost for r in period.materials):
        return period, None
    if repeat.supplier and paths(trial)[repeat.material][0] != repeat.supplier:
        return period, None
    order, supplier, day, updated = accept_supply(
        trial, period, repeat.material, repeat.accepted_bps
    )
    event = Breakdown(period.number, day, repeat.material, supplier, order)
    if order.unlocked:
        releases.append((order.recipient, order.unlocked, day))
    if order.exposed:
        rows.append(Payment(event.key, supplier, order.recipient, day, order.exposed, False))
    return updated, event
