"""Deterministic synthetic accepted deliveries and hypothetical disruptions."""

from dataclasses import dataclass, replace
from random import Random
from typing import Literal

FIRST_SHOCK = 10
LAST_SHOCK = 13
CATEGORIES = ("grain", "repairs", "transport", "vegetables", "clothing")
OPENING_CASH = 100
WEEKLY_INCOME = 4


@dataclass(frozen=True, slots=True)
class Offer:
    key: str
    week: int
    buyer: str
    supplier: str
    category: str
    amount: int
    alternative: str | None = None


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    stopped: int = 0
    permanent: bool = False
    after_clearing: bool = False
    squeeze: bool = False
    stop_supplies: bool = False
    weekly_income: int = WEEKLY_INCOME
    debt_limit: int | None = None
    offset_limit: int | None = None
    market: Literal["regular", "one_way", "matched", "limited_match"] = "regular"

    def halted(self, week: int) -> bool:
        return week >= FIRST_SHOCK and (week <= LAST_SHOCK or self.permanent)

    def offer(self, item: Offer, categories: dict[str, str]) -> Offer:
        if self.market == "one_way" and item.buyer > item.supplier:
            return replace(
                item, buyer=item.supplier, supplier=item.buyer, category=categories[item.buyer]
            )
        if self.market == "limited_match" and (int(item.buyer[1:]) + item.week) % 2:
            return item
        if self.market in {"matched", "limited_match"} and item.alternative is not None:
            if categories[item.alternative] != item.category or item.alternative == item.buyer:
                raise ValueError("Incompatible substitute")
            return replace(item, supplier=item.alternative)
        return item


def scenarios(members: int) -> tuple[Scenario, ...]:
    group = members // 10
    return (
        Scenario("baseline"),
        Scenario("hub_before", stopped=1),
        Scenario("hub_after", stopped=1, after_clearing=True),
        Scenario("group_pause", stopped=group),
        Scenario("group_default", stopped=group, permanent=True),
        Scenario("group_exit", stopped=group, permanent=True, stop_supplies=True),
        Scenario("no_inflow", weekly_income=0),
        Scenario("cash_squeeze", squeeze=True),
        Scenario("combined", stopped=group, squeeze=True),
        Scenario("credit_brake", stopped=group, squeeze=True, debt_limit=100),
        Scenario("offset_cap", stopped=group, squeeze=True, offset_limit=10),
        Scenario("limited_match", stopped=group, squeeze=True, market="limited_match"),
        Scenario("matched", stopped=group, squeeze=True, market="matched"),
        Scenario("one_way", market="one_way"),
    )


def generate(seed: int, members: int, weeks: int) -> tuple[dict[str, str], list[list[Offer]]]:
    rng = Random(seed)
    people = [f"M{i:03}" for i in range(members)]
    categories = {m: CATEGORIES[i % len(CATEGORIES)] for i, m in enumerate(people)}
    layout = people.copy()
    rng.shuffle(layout)
    # Stable local trading groups, plus flexible orders and a high-turnover hub.
    groups = [layout[i : i + 4] for i in range(0, members, 4)]
    if len(groups[-1]) == 1:
        groups[-1].append(groups[-2].pop())
    vendors = {k: [m for m in people if categories[m] == k] for k in CATEGORIES}

    def batch(week: int) -> list[Offer]:
        offers: list[Offer] = []

        def add(buyer: str, supplier: str, alternative: str | None = None) -> None:
            offers.append(
                Offer(
                    f"W{week:02}-{len(offers):04}",
                    week,
                    buyer,
                    supplier,
                    categories[supplier],
                    rng.randint(15, 45),
                    alternative,
                )
            )

        for group in groups:
            for i, buyer in enumerate(group):
                add(buyer, group[(i + 1) % len(group)])
                # A willing alternative has the same product, price, amount and due date.
                peer = group[i - 1]
                supplier = rng.choice([m for m in vendors[categories[peer]] if m != buyer])
                add(buyer, supplier, peer)
        for _ in range(members // 20):
            add(people[0], rng.choice(people[1:]))
            add(rng.choice(people[1:]), people[0])
        return offers

    return categories, [batch(w) for w in range(1, weeks + 1)]
