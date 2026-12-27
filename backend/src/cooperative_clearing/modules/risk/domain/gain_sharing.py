"""Fund temporary shortfalls and member dividends from settled incremental margin only."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from cooperative_clearing.modules.risk.domain.adaptive_sharing import (
    BenefitDecision,
    BenefitPolicy,
    Conditions,
    limits,
    premium_capacity,
)
from cooperative_clearing.modules.risk.domain.reserve import _split


class SharingRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    adaptive: BenefitPolicy | None = Field(None, exclude_if=lambda v: v is None)
    pool_bps: int = Field(7500, strict=True, ge=0, le=10000)
    protect_bps: int = Field(10000, strict=True, ge=0, le=10000)
    reserve_lots: int = Field(2, strict=True, ge=0, le=1000)

    def purchase_budget(self, funds: int, price: int, reference: int, matched_payment: int) -> int:
        """Protect the next lot from expansion without displacing a matched purchase."""
        return min(funds, max(matched_payment, funds - self.floor(price, reference)))

    def floor(self, price: int, reference: int) -> int:
        return min(reference, (price * self.protect_bps + 9999) // 10000)


@dataclass(frozen=True)
class Participant:
    earnings: int  # New orders, net of replacement cost. No storage savings or prior earnings.
    change: int  # Position relative to the matched primary round, before this settlement.
    free: int  # Collectible cash after invoices, buffers and physical fulfilment.
    wallet: int | None = None
    floor: int = 0
    buyer_need: int = 0
    maker_need: int = 0
    premium_base: int = 0
    premium: int = 0


@dataclass(frozen=True)
class ShareLine[N]:
    contribution: N
    compensation: N
    dividend: N
    net: N
    protected: N
    wallet_gap: N
    unpaid: N
    insurance: Annotated[N | None, Field(exclude_if=lambda v: v is None)] = None
    buyer_support: Annotated[N | None, Field(exclude_if=lambda v: v is None)] = None
    maker_support: Annotated[N | None, Field(exclude_if=lambda v: v is None)] = None


@dataclass(frozen=True)
class SharingTotals[N]:
    opening: N
    margin: N
    contributed: N
    wallet_need: N
    wallet_gap: N
    needed: N
    paid: N
    unpaid: N
    dividends: N
    balance: N


@dataclass(frozen=True)
class Distribution:
    totals: SharingTotals[int]
    lines: dict[str, ShareLine[int]]
    cursor: int
    dynamic: BenefitDecision[int] | None = None


def distribute(
    rules: SharingRules,
    price: int,
    people: dict[str, Participant],
    *,
    opening: int = 0,
    cursor: int = 0,
    conditions: Conditions | None = None,
    recent_paid: Sequence[int] = (),
    previous_target: int = 0,
) -> Distribution:
    """Settle once after delivery. A transfer raises both cash and position by the same amount."""
    if not people or price <= 0 or opening < 0:
        raise ValueError("invalid settlement")
    available = {}
    wallets = {}
    residual = {}
    for k, p in people.items():
        if min(p.free, p.floor) < 0 or (p.wallet is None and p.floor):
            raise ValueError("invalid liquid floor")
        cash = p.free if p.wallet is None else min(p.free, p.wallet - p.floor)
        available[k] = max(0, min(p.earnings, p.change, cash))
        wallets[k] = max(0, p.floor - (p.wallet or 0))
        residual[k] = max(0, -p.change - wallets[k])
    # Internal transfer prices cancel. A loss on one side reduces the amount
    # the whole group may collect even when the profitable side has ample cash.
    margin = max(0, sum(p.earnings for p in people.values()))
    eligible = min(margin, sum(available.values()))
    target = rules.reserve_lots * price
    rate = rules.pool_bps
    needed = sum(wallets.values()) + sum(residual.values())
    policy = rules.adaptive
    if policy:
        if conditions is None:
            raise ValueError("adaptive settlement requires current conditions")
        target, rate = limits(
            policy,
            conditions,
            price=price,
            ceiling=target,
            max_rate=rate,
            opening=opening,
            previous_target=previous_target,
            recent_paid=recent_paid,
            need=needed,
            eligible=eligible,
        )
    contributed = eligible * rate // 10000
    charges = _split(available, contributed)
    funds = opening + contributed
    liquid = _split(wallets, funds)
    rest = _split(residual, funds - sum(liquid.values()))
    paid = sum(liquid.values()) + sum(rest.values())
    balance = min(funds - paid, target)
    surplus = funds - paid - balance
    premiums = dict.fromkeys(people, 0)
    buyers = dict.fromkeys(people, 0)
    makers = dict.fromkeys(people, 0)
    decision = None
    if policy and conditions:
        # Keep the entire opening balance out of insurance, even on release.
        fresh = max(0, contributed - paid - max(0, balance - opening))
        authorized = min(
            fresh,
            contributed * policy.insurance_bps // 10000,
            conditions.fund_gap,
            conditions.premium_room,
        )
        caps = {
            k: premium_capacity(p.premium_base, p.premium, charges[k], conditions.cap_bps)
            for k, p in people.items()
        }
        premiums = _split(caps, authorized)
        # One cash position per member. Compensation already paid reduces
        # both needs, and a dual-role member cannot claim the same gap twice.
        needs = {}
        for k, p in people.items():
            restored = liquid[k] + rest[k]
            needs[k] = max(0, max(p.buyer_need, p.maker_need) - restored)
        support = _split(needs, (surplus - sum(premiums.values())) * policy.priority_bps // 10000)
        for k, p in people.items():
            buyers[k] = min(support[k], max(0, p.buyer_need - liquid[k] - rest[k]))
            makers[k] = support[k] - buyers[k]
        decision = BenefitDecision(
            target,
            rate,
            conditions.postponed,
            conditions.fund_gap,
            conditions.premium_room,
            sum(premiums.values()),
            sum(buyers.values()),
            sum(makers.values()),
        )
    dividends = surplus - sum(premiums.values()) - sum(buyers.values()) - sum(makers.values())
    equal, extra = divmod(dividends, len(people))
    lines = {}
    for i, k in enumerate(sorted(people)):
        compensation = liquid[k] + rest[k]
        dividend = equal + int((i - cursor) % len(people) < extra)
        benefit = compensation + dividend + buyers[k] + makers[k] - charges[k]
        lines[k] = ShareLine(
            charges[k],
            compensation,
            dividend,
            benefit,
            people[k].floor,
            wallets[k] - liquid[k],
            wallets[k] + residual[k] - compensation,
            premiums[k] if policy else None,
            buyers[k] if policy else None,
            makers[k] if policy else None,
        )
    if sum(m.net for m in lines.values()) + balance + sum(premiums.values()) != opening or (
        needed > paid and surplus
    ):
        raise AssertionError("unfunded compensation or double distribution")
    totals = SharingTotals(
        opening,
        margin,
        contributed,
        sum(wallets.values()),
        sum(wallets.values()) - sum(liquid.values()),
        needed,
        paid,
        needed - paid,
        dividends,
        balance,
    )
    return Distribution(totals, lines, (cursor + extra) % len(people), decision)
