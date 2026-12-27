"""Counterfactual interruption of a specific funded group, without reselection."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal, localcontext
from typing import Literal

from pydantic import Field

from cooperative_clearing.modules.clearing.domain.early_warning import ZERO, Payment
from cooperative_clearing.modules.risk.domain.cycle import (
    CYCLES,
    DAYS,
    Bid,
    Programme,
    Search,
    _Book,
)
from cooperative_clearing.modules.risk.domain.demand import payment_late
from cooperative_clearing.modules.risk.domain.production import Code, Input
from cooperative_clearing.modules.risk.domain.types import risk_error


class Shock(Input):
    period: int = Field(strict=True, ge=1, le=CYCLES)
    material: Code | None = None


@dataclass(frozen=True, slots=True)
class Claim:
    kind: Literal["refund", "loan"]
    payer: str
    recipient: str
    due: date
    amount: Decimal
    paid: Decimal
    outstanding: Decimal


@dataclass(frozen=True, slots=True)
class Aftermath:
    through: date
    old_arrears: Decimal
    refund_due: Decimal
    loan_due: Decimal
    buyer_gap: Decimal
    funds: Decimal


@dataclass(frozen=True, slots=True)
class Interruption:
    period: int
    material: str | None
    failed_at: date
    supplier: str
    prepaid: Decimal
    released: Decimal
    refunded: Decimal
    refund_due: Decimal
    loan_due: Decimal
    claims: list[Claim]
    periods: list[Aftermath]
    stock: dict[str, Decimal]
    shortage: dict[str, Decimal]
    replacement_cost: Decimal
    sales: Decimal
    lost_sales: Decimal
    external: Decimal
    wear: Decimal
    wear_gap: Decimal
    delayed: int
    closing: dict[str, Decimal]


def _shares(bids: tuple[Bid, ...], advance: Decimal, bps: int, scale: int) -> dict[str, Decimal]:
    # Split whole monetary quanta by actual caps, then distribute the remainder
    # in deterministic order. No buyer funds more than the agreed advance.
    quantum = Decimal(1).scaleb(-scale)
    caps = {
        b.buyer: int((b.goods * bps / 10000 / quantum).to_integral_value(rounding=ROUND_FLOOR))
        for b in bids
    }
    return apportion(advance, {k: v * quantum for k, v in caps.items()}, scale)


def apportion(value: Decimal, limits: dict[str, Decimal], scale: int) -> dict[str, Decimal]:
    """Largest remainders in monetary quanta, independently of input order."""
    if not value:
        return dict.fromkeys(limits, ZERO)
    quantum = Decimal(1).scaleb(-scale)
    caps = {k: int(v / quantum) for k, v in limits.items()}
    total = sum(caps.values())
    amount = int(value / quantum)
    if not 0 < amount <= total:
        raise risk_error("CYCLE_BALANCE", 409)
    shares = {k: divmod(amount * v, total) for k, v in caps.items()}
    spare = amount - sum(q for q, _ in shares.values())
    extra = set(sorted(caps, key=lambda k: (-shares[k][1], k))[:spare])
    return {k: quantum * (q + int(k in extra)) for k, (q, _) in shares.items()}


def disrupt(search: Search, choice: Programme, shock: Shock) -> Interruption | None:
    """Return None for a run with no payment exposed to the requested event."""
    with localcontext(prec=112):
        trial = search.trial
        bids = tuple(b for b in search.bids if b.buyer in choice.buyers)
        index = shock.period - 1
        p = choice.periods[index]
        maker = trial.market.maker
        start = p.through - timedelta(days=DAYS - 1)
        external = p.cumulative_external
        wear = p.cumulative_wear
        sales = sum((q.goods for q in choice.periods[: index + 1]), ZERO)
        stock = {r.code: r.closing for r in p.materials}
        claims = []
        unspent = None
        if shock.material is None:
            if not p.advance:
                return None
            # The completed batch is lost before handover. No freight or sale
            # is earned. Only uncommitted funds return automatically.
            supplier = maker
            failed = start + timedelta(days=trial.market.delivery)
            prepaid = p.advance
            shares = _shares(bids, p.advance, trial.terms.advance_bps, trial.market.scale)
            unspent = {b.buyer: b.goods + b.freight - shares[b.buyer] for b in bids}
            for key, amount in shares.items():
                if amount:
                    claims.append(Payment("cycle/refund/" + key, maker, key, failed, amount, False))
            if trial.lender and p.draw:
                claims.append(
                    Payment("cycle/loan", maker, trial.lender, p.sale, p.draw + p.fee, False, False)
                )
            sales -= p.goods
            wear -= p.wear
            # Purchases already ordered are binding. No income or inventory
            # from replenishment that depended on the cancelled sale.
            for r in p.materials:
                if r.ordered and r.ordered > start:
                    stock[r.code] -= r.purchased
                    external -= r.cost
            if p.local:
                external += sum((s.income for s in p.local.steps if s.ordered > start), ZERO)
        else:
            chain = trial.terms.chain
            if not chain or shock.material not in chain.sources:
                raise risk_error("CHAIN_INVALID")
            raw = next(r for r in p.materials if r.code == shock.material)
            if not raw.arrival or not raw.cost:
                return None
            # This is the refill for the next run. Upstream work and the current
            # sale are honoured, but the direct supplier owes the full prepayment.
            supplier = chain.sources[raw.code][0].member_id
            prepaid = raw.cost
            failed = raw.arrival
            stock[raw.code] -= raw.purchased
            claims.append(Payment("cycle/refund/" + maker, supplier, maker, failed, prepaid, False))

        book = _Book(trial.opening.copy())
        for i, previous in enumerate(choice.periods[:index]):
            trial.post(book, bids, previous, trial.calendar[i])
        trial.post(book, bids, p, trial.calendar[index] + claims, unspent)
        periods = []
        for i in range(index, CYCLES):
            if i > index:
                book.close(trial.calendar[i], trial.start + timedelta(days=i * DAYS))
            funds = sum(book.cash.values(), ZERO)
            if (
                funds + external + wear != sum(trial.opening.values(), ZERO)
                or min(stock.values()) < 0
            ):
                raise risk_error("CYCLE_BALANCE", 409)
            outstanding = {u.key: u.amount for u in book.unpaid}
            old = sum((v for k, v in outstanding.items() if not k.startswith("cycle/")), ZERO)
            loan = outstanding.get("cycle/loan", ZERO)
            refund = sum(outstanding.values(), ZERO) - old - loan
            gap = sum((max(ZERO, b.goods + b.freight - book.cash[b.buyer]) for b in bids), ZERO)
            periods.append(Aftermath(choice.periods[i].through, old, refund, loan, gap, funds))
        ledger = []
        for c in claims:
            paid = sum((amount for _, amount in book.flows.get(c.key, [])), ZERO)
            left = outstanding.get(c.key, ZERO)
            if paid + left != c.amount:
                raise risk_error("CYCLE_BALANCE", 409)
            ledger.append(
                Claim(
                    "loan" if c.key == "cycle/loan" else "refund",
                    c.payer,
                    c.recipient,
                    c.deadline,
                    c.amount,
                    paid,
                    left,
                )
            )
        delayed = sum(
            payment_late(rows, book.flows.get(k, [])) for k, rows in trial.reference.flows.items()
        )
        # The refund belongs to the cash ledger. It does not replace the
        # physical input, even if every claim was paid by the final cutoff.
        shortage = {
            r.code: r.closing - stock[r.code] for r in p.materials if r.closing > stock[r.code]
        }
        replacement_cost = sum(
            (trial.money(q * trial.terms.restock[code].price) for code, q in shortage.items()), ZERO
        )
        return Interruption(
            shock.period,
            shock.material,
            failed,
            supplier,
            prepaid,
            sum((unspent or {}).values(), ZERO),
            prepaid - refund,
            refund,
            loan,
            ledger,
            periods,
            stock,
            shortage,
            replacement_cost,
            sales,
            choice.sales - sales,
            external,
            wear,
            p.cumulative_wear - wear,
            delayed,
            book.cash,
        )
