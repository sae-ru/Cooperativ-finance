"""Settle the accepted part of one batch and trace every unit of the prepayment."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal

from cooperative_clearing.modules.clearing.domain.early_warning import ZERO, Payment
from cooperative_clearing.modules.risk.domain.cycle import DAYS, Bid, CyclePeriod, _Book, _Trial
from cooperative_clearing.modules.risk.domain.interruption import Shock, _shares, apportion
from cooperative_clearing.modules.risk.domain.types import risk_error


@dataclass(frozen=True, slots=True)
class Acceptance:
    recipient: str
    ordered: Decimal
    accepted: Decimal
    invoice: Decimal
    earned: Decimal
    prepaid: Decimal
    held: Decimal
    unlocked: Decimal
    exposed: Decimal
    covered: Decimal = ZERO
    refunded: Decimal = ZERO
    due: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class Incident:
    day: date
    supplier: str
    orders: list[Acceptance]
    contributions: dict[str, Decimal]
    shortage: dict[str, Decimal]
    sales: Decimal
    external: Decimal
    wear: Decimal
    loan_paid: Decimal


def _floor(value: Decimal, scale: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_FLOOR)


def _accept(
    key: str,
    quantity: Decimal,
    invoice: Decimal,
    prepaid: Decimal,
    held: Decimal,
    ratio: int,
    scale: int,
    money_scale: int,
    freight: Decimal = ZERO,
) -> Acceptance:
    accepted = _floor(quantity * ratio / 10000, scale)
    earned = _floor(invoice * accepted / quantity, money_scale)
    # Freight is per order, so it is released only if nothing was delivered.
    unlocked = invoice - max(prepaid, earned) + (ZERO if accepted else freight)
    return Acceptance(
        key,
        quantity,
        accepted,
        invoice,
        earned,
        prepaid,
        held,
        unlocked,
        max(ZERO, prepaid - earned),
    )


def _goods(trial: _Trial, bids: tuple[Bid, ...], p: CyclePeriod, ratio: int) -> list[Acceptance]:
    market = trial.market
    if ratio and not market.divisible:
        raise risk_error("RESTART_INVALID")
    target = p.advance + (p.funding.held if p.funding else ZERO)
    caps = _shares(bids, target, trial.terms.advance_bps, market.scale)
    paid = apportion(p.advance, caps, market.scale)
    return [
        _accept(
            b.buyer,
            b.quantity,
            b.goods,
            paid[b.buyer],
            caps[b.buyer] - paid[b.buyer],
            ratio,
            market.product_scale,
            market.scale,
            b.freight,
        )
        for b in bids
    ]


def accept_supply(
    trial: _Trial, p: CyclePeriod, code: str, ratio: int
) -> tuple[Acceptance, str, date, CyclePeriod]:
    if not p.local or not trial.terms.chain or code not in trial.terms.chain.sources:
        raise risk_error("RESTART_INVALID")
    raw = next(r for r in p.materials if r.code == code)
    if not raw.arrival or not raw.cost:
        raise risk_error("RESTART_INVALID")
    steps = p.local.steps.copy()
    index = next(
        i
        for i, s in enumerate(steps)
        if s.code == code and s.payer == trial.market.maker and not s.initial
    )
    step = steps[index]
    held = ZERO
    stages = trial.terms.stages
    if stages:
        # Upstream work and processing are already funded. Only the direct
        # supplier's remaining income can be withheld without a second loan.
        early = _floor(raw.cost * (stages.start_bps + stages.work_bps) / 10000, trial.market.scale)
        held = min(raw.cost - early, step.income)
    order = _accept(
        step.payer,
        raw.purchased,
        raw.cost,
        raw.cost - held,
        held,
        ratio,
        trial.scales.get(code, 12),
        trial.market.scale,
    )
    steps[index] = replace(step, income=step.income - order.unlocked)
    return order, step.member_id, raw.arrival, replace(p, local=replace(p.local, steps=steps))


def _shares_for_loss(
    exposure: dict[str, Decimal], limits: dict[str, Decimal], bps: int, scale: int
) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    total = sum(exposure.values(), ZERO)
    cover = min(sum(limits.values(), ZERO), _floor(total * bps / 10000, scale))
    return apportion(cover, limits, scale), apportion(cover, exposure, scale)


def _cover_at_close(
    book: _Book, limits: dict[str, Decimal], bps: int, scale: int, orders: list[Acceptance]
) -> dict[str, Decimal]:
    # The pledge was locked through the last settlement of this window.
    # Divert the covered part of its end-of-day release to the claimants.
    # Both recipients and contributors can first use this cash tomorrow.
    outstanding = {p.recipient: p.amount for p in book.unpaid if p.key.startswith("cycle/refund/")}
    spent, shares = _shares_for_loss(outstanding, limits, bps, scale)
    for party, amount in spent.items():
        if amount > book.cash[party]:
            raise risk_error("CYCLE_BALANCE", 409)
        book.cash[party] -= amount
    unpaid = []
    for claim in book.unpaid:
        if not claim.key.startswith("cycle/refund/"):
            unpaid.append(claim)
            continue
        covered = shares[claim.recipient]
        book.cash[claim.recipient] += covered
        if claim.amount > covered:
            unpaid.append(replace(claim, amount=claim.amount - covered))
    book.unpaid = unpaid
    for i, o in enumerate(orders):
        orders[i] = replace(o, covered=shares.get(o.recipient, ZERO))
    return spent


def settle_incident(
    trial: _Trial,
    book: _Book,
    bids: tuple[Bid, ...],
    p: CyclePeriod,
    shock: Shock,
    ratio: int,
    immediate: bool,
) -> Incident:
    start = p.through - timedelta(days=DAYS - 1)
    maker = trial.market.maker
    scale = trial.market.scale
    supplier = maker
    day = start + timedelta(days=trial.market.delivery)
    external = p.cumulative_external
    wear = p.cumulative_wear
    sales = p.goods
    loan_paid = p.draw + p.fee
    missing: dict[str, Decimal] = {}
    claims: list[Payment] = []
    override = None
    cancel = False
    if shock.material:
        order, supplier, day, p = accept_supply(trial, p, shock.material, ratio)
        orders = [order]
        missing[shock.material] = order.ordered - order.accepted
    else:
        orders = _goods(trial, bids, p, ratio)
        sales = sum((o.earned for o in orders), ZERO)
        freight = sum((b.freight for o, b in zip(orders, bids, strict=True) if o.accepted), ZERO)
        override = [(trial.market.carrier, freight, day)]
        available = sum((max(ZERO, o.earned - o.prepaid) for o in orders), ZERO)
        # Credit is repaid from the accepted price first. Any shortfall remains
        # a real obligation, not a presumed lender write-off.
        if trial.lender and loan_paid:
            paid = min(available, loan_paid)
            override.append((trial.lender, paid, p.sale))
            if paid < loan_paid:
                claims.append(
                    Payment(
                        "cycle/loan", maker, trial.lender, p.sale, loan_paid - paid, False, False
                    )
                )
            loan_paid = paid
            available -= paid
        funded_wear = min(available, p.wear)
        wear -= p.wear - funded_wear
        available -= funded_wear
        late = [r for r in p.materials if r.ordered and r.ordered > start]
        cost = sum((r.cost for r in late), ZERO)
        if available >= cost:
            available -= cost
        else:
            cancel = True
            missing = {r.code: r.purchased for r in late}
            external -= cost
            if p.local:
                external += sum((s.income for s in p.local.steps if s.ordered > start), ZERO)
        override.append((maker, available, p.sale))

    stages = trial.terms.stages
    limits = stages.pledges if stages else {}
    exposure = {o.recipient: o.exposed for o in orders}
    bps = stages.cover_bps if stages else 0
    spent, shares = _shares_for_loss(exposure, limits, bps if immediate else 0, scale)
    releases = []
    for i, o in enumerate(orders):
        compensation = shares[o.recipient]
        residual = o.exposed - compensation
        orders[i] = replace(o, covered=compensation)
        releases.append((o.recipient, o.unlocked + compensation, day))
        if residual:
            claims.append(
                Payment("cycle/refund/" + o.recipient, supplier, o.recipient, day, residual, False)
            )
    trial.post(
        book,
        bids,
        p,
        trial.calendar[p.number - 1] + claims,
        compensation=spent,
        payouts=override,
        cancel_late=cancel,
        extra=releases,
    )
    if limits and not immediate:
        spent = _cover_at_close(book, limits, bps, scale, orders)
    return Incident(day, supplier, orders, spent, missing, sales, external, wear, loan_paid)
