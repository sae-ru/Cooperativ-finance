"""Deterministic integer allocation of residual orders after the primary cutoff."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

Kind = Literal["TRANSFER", "OWN", "SPOT"]


@dataclass(frozen=True)
class Terms:
    price: int
    raw: int
    wage: int
    storage: int
    freight: int
    transfer: int


@dataclass(frozen=True)
class Position:
    cash: int
    owned: int = 0
    release: int = 0
    capacity: int = 0
    limit: int = 0
    line_capacity: int | None = None


@dataclass(frozen=True)
class Job:
    producer: str
    buyer: str
    missing: int


@dataclass(frozen=True)
class Link:
    source: str
    producer: str
    transfer: bool
    substitute: bool


@dataclass(frozen=True)
class Move:
    kind: Kind
    source: str
    producer: str
    buyer: str
    lots: int


@dataclass(frozen=True)
class Change:
    spent: int
    received: int
    owned: int
    paid: int
    unpaid: int
    delta: int
    loss: int


@dataclass(frozen=True)
class Allocation:
    moves: list[Move]
    changes: dict[str, Change]
    filled: int
    replaced: int
    spot: int
    storage: int
    freight: int
    optimal: bool


Key = tuple[str, str]


@dataclass(frozen=True)
class _Route:
    kind: Kind
    source: str
    job: Job
    cost: int
    maker: str
    use: dict[Key, int]
    gain: int
    loss: int


def _route(t: Terms, source: str, job: Job, kind: Kind, enforce: bool) -> _Route:
    # There are three distinct parties. Buyers receive a lot valued at the
    # quoted price. Someone else's profit never increases a personal allowance.
    maker = job.producer if kind == "TRANSFER" else source
    use = {("order", job.producer): 1, ("cash", job.buyer): t.price}
    expense = t.wage + t.freight
    donor_gain = 0
    if kind == "SPOT":
        use["spot", ""] = 1
        expense += t.raw
    else:
        use["release", source] = 1
        donor_gain = t.storage - t.raw
    if kind == "TRANSFER":
        expense += t.transfer
        donor_gain += t.transfer
    else:
        use["capacity", source] = 1
    use["line", maker] = 1
    use["cash", maker] = expense
    maker_gain = t.price - expense
    if maker == source:
        maker_gain += donor_gain
        donor_gain = 0
    loss = max(0, -maker_gain) + max(0, -donor_gain)
    if enforce:
        if maker_gain < 0:
            use["loss", maker] = -maker_gain
        if donor_gain < 0:
            use["loss", source] = -donor_gain
    return _Route(kind, source, job, expense, maker, use, maker_gain + donor_gain, loss)


def _search(routes: list[_Route], free: dict[Key, int], search: int) -> tuple[list[Move], bool]:
    """Branch on quantities. A cutoff can lose optimality, never feasibility."""
    best: tuple[int, int, int] = (0, 0, 0)
    chosen: list[Move] = []
    path: list[Move] = []
    remaining = search
    stopped = False

    def bound(route: _Route) -> int:
        return min(free[key] // amount for key, amount in route.use.items())

    def visit(index: int, count: int, loss: int, gain: int) -> None:
        nonlocal best, chosen, remaining, stopped
        if remaining <= 0:
            stopped = True
            return
        remaining -= 1
        score = (count, -loss, gain)
        if score > best:
            best, chosen = score, path.copy()
        while index < len(routes) and not bound(routes[index]):
            index += 1
        if index == len(routes):
            return
        # Relax shared budgets, but count each buyer, machine and stock only once.
        # These are separate upper bounds. None requires assigning a route yet.
        by_order: dict[str, int] = defaultdict(int)
        maker_cost: dict[str, int] = {}
        sources: set[str] = set()
        buyers: dict[str, int] = {}
        max_gain = spot_gain = 0
        min_loss = routes[index].loss
        for r in routes[index:]:
            possible = bound(r)
            if not possible:
                continue
            by_order[r.job.producer] += possible
            buyers[r.job.buyer] = free["cash", r.job.buyer] // r.use["cash", r.job.buyer]
            maker_cost[r.maker] = min(maker_cost.get(r.maker, r.cost), r.cost)
            if r.kind == "SPOT":
                spot_gain = max(spot_gain, r.gain)
            else:
                sources.add(r.source)
            max_gain = max(max_gain, r.gain)
        prepaid = sum(free["release", k] for k in sources)
        potential = min(
            sum(min(free["order", k], v) for k, v in by_order.items()),
            sum(buyers.values()),
            sum(min(free["line", k], free["cash", k] // cost) for k, cost in maker_cost.items()),
            prepaid + free["spot", ""],
        )
        best_paid = min(prepaid, potential)
        ceiling = (
            count + potential,
            -loss - min_loss * potential,
            gain + best_paid * max_gain + (potential - best_paid) * spot_gain,
        )
        if ceiling <= best:
            return
        option = routes[index]
        for n in range(bound(option), -1, -1):
            if stopped:
                return
            if n:
                path.append(
                    Move(option.kind, option.source, option.job.producer, option.job.buyer, n)
                )
                for key, amount in option.use.items():
                    free[key] -= n * amount
            visit(index + 1, count + n, loss + n * option.loss, gain + n * option.gain)
            if n:
                path.pop()
                for key, amount in option.use.items():
                    free[key] += n * amount
            if ceiling <= best:
                return

    visit(0, 0, 0, 0)
    return chosen, not stopped


@dataclass(frozen=True)
class RoutingPriority:
    urgent: Mapping[str, int]
    entry: Mapping[str, int]
    protected: Mapping[str, int]
    wallets: Mapping[str, int]
    stock: int


def optimize(
    terms: Terms,
    positions: Mapping[str, Position],
    jobs: Sequence[Job],
    stock: int,
    links: Sequence[Link],
    *,
    enforce: bool = True,
    search: int = 20000,
    additional: Mapping[str, int] | None = None,
    reorders: Mapping[str, int] | None = None,
    priority: RoutingPriority | None = None,
) -> Allocation:
    free: dict[Key, int] = {("spot", ""): stock}
    for k, p in positions.items():
        # Reserve all carrying costs before routing. Savings and proceeds are
        # released only at the end of the round, never recycled as financing.
        free["cash", k] = max(0, p.cash - p.owned * terms.storage)
        free["release", k] = min(p.owned, p.release)
        free["capacity", k] = p.capacity
        free["line", k] = p.capacity if p.line_capacity is None else p.line_capacity
        free["loss", k] = p.limit
    wanted = {j.producer: j for j in jobs}
    for job in jobs:
        free["order", job.producer] = job.missing
        if positions[job.producer].line_capacity is None:
            free["line", job.producer] += job.missing
    moves: list[Move] = []
    optimal = True
    filled_by_job = dict.fromkeys(wanted, 0)

    def allocate(limits: Mapping[str, int]) -> None:
        nonlocal optimal
        for key in wanted:
            free["order", key] = max(0, limits.get(key, 0) - filled_by_job[key])
        selected, complete = _round(terms, wanted, links, free, enforce, search)
        optimal = optimal and complete
        for move in selected:
            route = _route(terms, move.source, wanted[move.producer], move.kind, enforce)
            filled_by_job[move.producer] += move.lots
            for resource, units in route.use.items():
                free[resource] -= units * move.lots
        moves.extend(selected)

    # Limits are cumulative. The same slot or money cannot serve two tiers.
    ordinary = {k: j.missing for k, j in wanted.items()}
    if priority:
        previous: Mapping[str, int] = {}
        for tier in (priority.urgent, priority.entry, priority.protected):
            if tier != previous:
                allocate({k: min(ordinary[k], v) for k, v in tier.items() if k in ordinary})
                previous = tier
    allocate(ordinary)
    if priority:
        # These reserves apply only to the optional rounds.
        for buyer, amount in priority.wallets.items():
            free["cash", buyer] = max(0, free["cash", buyer] - max(0, amount))
        free["spot", ""] = max(0, free["spot", ""] - max(0, priority.stock))
    limits = ordinary
    for requests in (additional, reorders):
        if not requests:
            continue
        # Never retry a lower-priority order with a higher tier unfilled.
        allowed = {
            k: n + requests[k]
            for k, n in limits.items()
            if filled_by_job[k] == n and requests.get(k, 0) > 0
        }
        allocate(allowed)
        limits = limits | allowed
    spent: dict[str, int] = defaultdict(int)
    income: dict[str, int] = defaultdict(int)
    used: dict[str, int] = defaultdict(int)
    goods: dict[str, int] = defaultdict(int)
    losses: dict[str, int] = defaultdict(int)
    filled = replaced = spot = 0
    for m in moves:
        n = m.lots
        filled += n
        r = _route(terms, m.source, wanted[m.producer], m.kind, True)
        spent[m.buyer] += n * terms.price
        goods[m.buyer] += n * terms.price
        income[r.maker] += n * terms.price
        spent[r.maker] += n * r.cost
        if m.kind == "TRANSFER":
            income[m.source] += n * terms.transfer
        else:
            replaced += n
        if m.kind == "SPOT":
            spot += n
        else:
            used[m.source] += n
        for (key, member), amount in r.use.items():
            if key == "loss":
                losses[member] += n * amount
    changes = {}
    for k, p in positions.items():
        owned = p.owned - used[k]
        bill = owned * terms.storage
        paid = min(p.cash - spent[k], bill)
        delta = income[k] + goods[k] - spent[k] - used[k] * (terms.raw - terms.storage)
        if min(owned, paid) < 0 or (enforce and losses[k] > p.limit):
            raise AssertionError("personal limit or cash exceeded")
        changes[k] = Change(spent[k], income[k], owned, paid, bill - paid, delta, losses[k])
    if sum(spent.values()) - sum(income.values()) != (
        filled * (terms.wage + terms.freight) + spot * terms.raw
    ):
        raise AssertionError("unmatched internal transfer")
    storage = sum(c.paid + c.unpaid for c in changes.values())
    return Allocation(
        moves, changes, filled, replaced, spot, storage, filled * terms.freight, optimal
    )


def _round(
    terms: Terms,
    wanted: dict[str, Job],
    links: Sequence[Link],
    free: dict[Key, int],
    enforce: bool,
    search: int,
) -> tuple[list[Move], bool]:
    routes = []
    for link in links:
        j = wanted.get(link.producer)
        if not j or not free["order", j.producer] or link.source in {j.buyer, j.producer}:
            continue
        kinds: list[Kind] = []
        if link.transfer:
            kinds.append("TRANSFER")
        if link.substitute:
            kinds.extend(["OWN", "SPOT"])
        for kind in kinds:
            r = _route(terms, link.source, j, kind, enforce)
            if r.gain >= 0 and all(free[key] >= v for key, v in r.use.items()):
                routes.append(r)
    routes.sort(key=lambda r: (r.loss, -r.gain, r.job.producer, r.source, r.kind))
    return _search(routes, free, search)
