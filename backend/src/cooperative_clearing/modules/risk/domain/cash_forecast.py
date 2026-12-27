"""Cash before each deadline. A forecast is neither a deposit nor a line of credit."""

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext

from cooperative_clearing.modules.clearing.domain.early_warning import Payment
from cooperative_clearing.modules.risk.domain.insurance import units
from cooperative_clearing.modules.risk.domain.reserve import ZERO
from cooperative_clearing.modules.risk.domain.types import risk_error


@dataclass(frozen=True, slots=True)
class CashProjection:
    peak: Decimal
    planned: Decimal
    reserve: Decimal
    normal_low: Decimal
    stressed_low: Decimal
    no_receipts: Decimal
    critical_day: date
    first_gap: date | None


@dataclass(frozen=True, slots=True)
class MemberProjection:
    member_id: str
    cash: CashProjection
    before: Decimal
    suggested: Decimal
    after: Decimal


@dataclass(frozen=True, slots=True)
class FundingForecast:
    as_of: date
    through: date
    valid_until: datetime
    reserve_bps: int
    previous_total: Decimal
    members: list[MemberProjection]


def reserve_units(peak: int, bps: int) -> int:
    """Protect even a fractional last step."""
    if peak < 0 or not 0 <= bps <= 10_000:
        raise risk_error("LIQUIDITY_INVALID")
    return (peak * bps + 9999) // 10_000


def forecast_cash(
    member: str,
    today: date,
    opening: Decimal,
    rows: Iterable[Payment],
    orders: Mapping[date, Decimal],
    groups: Mapping[str, str],
    reserve_bps: int,
    scale: int,
) -> CashProjection:
    """Opening already excludes undated liabilities, deposits and systemic headroom."""
    with localcontext(prec=80):
        outgoing: dict[date, Decimal] = defaultdict(Decimal)
        incoming: dict[date, list[Payment]] = defaultdict(list)
        for day, amount in orders.items():
            if day < today or not units(amount, scale):
                raise risk_error("LIQUIDITY_INVALID")
            outgoing[day] += amount
        for row in rows:
            if row.payer == member:
                outgoing[max(today, row.deadline)] += row.amount
            elif row.recipient == member and not row.delayed:
                incoming[max(today, row.deadline)].append(row)

        # Worst rolling week of purchases, not a sum of overlapping weekly buffers.
        window: deque[date] = deque()
        weekly = peak = ZERO
        for day in sorted(outgoing):
            while window and (day - window[0]).days >= 7:
                weekly -= outgoing[window.popleft()]
            window.append(day)
            weekly += outgoing[day]
            peak = max(peak, weekly)
        reserve = Decimal(reserve_units(units(peak, scale), reserve_bps)).scaleb(-scale)

        paid = receipts = largest = ZERO
        by_group: dict[str, Decimal] = defaultdict(Decimal)
        normal = opening
        stressed = opening - reserve
        critical = today
        first_gap = today if stressed < ZERO else None
        for day in sorted(outgoing.keys() | incoming.keys()):
            paid += outgoing.get(day, ZERO)
            net = opening - paid + receipts
            normal = min(normal, net)
            # At a given date the worst single stopped group is the one whose
            # cumulative receipts were largest before that date.
            low = net - largest - reserve
            if low < stressed:
                critical, stressed = day, low
            if low < ZERO and first_gap is None:
                first_gap = day
            for flow in incoming.get(day, []):
                key = groups.get(flow.payer, flow.payer)
                by_group[key] += flow.amount
                largest = max(largest, by_group[key])
                receipts += flow.amount
        return CashProjection(
            peak,
            sum(orders.values(), ZERO),
            reserve,
            normal,
            stressed,
            opening - paid - reserve,
            critical,
            first_gap,
        )
