"""One independent production and emergency-payment ledger for a replay."""

from __future__ import annotations

from dataclasses import replace
from decimal import ROUND_FLOOR, Decimal
from typing import TYPE_CHECKING, Literal

from cooperative_clearing.modules.risk.domain.backup_economics import (
    BackupDecision,
    choose_backups,
)
from cooperative_clearing.modules.risk.domain.booking_accounts import (
    Allocation,
    EconomicMonth,
    collect,
    combine,
    release,
)
from cooperative_clearing.modules.risk.domain.booking_funding import (
    Calibration,
    FundingMonth,
    Prepayment,
    calibrate,
)
from cooperative_clearing.modules.risk.domain.booking_reserve import Outlook, Ranking
from cooperative_clearing.modules.risk.domain.production_incidents import (
    AssignmentStatus,
    BackupOrder,
    ContingencyPolicy,
    Emergency,
    IncidentMonth,
    aggregate,
    assign_backups,
    backup_market,
    finance,
    volume_match,
)

if TYPE_CHECKING:
    from cooperative_clearing.modules.clearing.stress.forecast import Schedule
    from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, Output
    from cooperative_clearing.modules.risk.domain.redistribution import Terms

Comparison = Literal[
    "ISSUED", "REACTIVE", "ZERO_BUDGET", "EXTERNAL", "INTACT",
    "UNFILTERED", "BLIND", "RETAINED", "PRODUCER_ONLY",
    "UNCALIBRATED", "PRIOR_ONLY", "SELF_FUNDED", "INVOICED",
    "NO_POOL", "IMMEDIATE", "ROTATION",
]


class Contingency:
    def __init__(
        self,
        spec: JointExperiment,
        schedule: Schedule,
        terms: Terms,
        policy: ContingencyPolicy,
        comparison: Comparison,
    ) -> None:
        assert spec.demand and spec.demand.priority and spec.routing
        order = spec.demand.priority
        assert order.forecast and order.forecast.revision
        fees = order.forecast.revision
        assert fees.selection and fees.selection.stability
        self.schedule, self.terms = schedule, terms
        self.settings, self.comparison = policy, comparison
        self.booking = Decimal(terms.price * fees.booking_bps).scaleb(-4)
        self.rate = Decimal(terms.price * fees.rush_bps).scaleb(-4)
        self.rush_limit = fees.selection.stability.rush_limit
        self.credit = [Decimal(0)] * 12
        self.plans: list[list[BackupOrder]] = []
        self.decisions: list[BackupDecision] = []
        self.accounts = [Allocation() for _ in range(12)]
        econ = policy.economics
        self.prices = econ.tariffs(terms.price, self.booking) if econ else [self.booking] * 12
        funding = econ.funding if econ and comparison != "INVOICED" else None
        if funding and comparison in ("SELF_FUNDED", "PRODUCER_ONLY"):
            eligible = tuple(
                p for p in funding.pledges or ()
                if comparison == "PRODUCER_ONLY" and p.role == "maker"
            )
            funding = funding.model_copy(update={"pledges": eligible or None})
        if funding and funding.pool and comparison in ("SELF_FUNDED", "PRODUCER_ONLY", "NO_POOL"):
            donors = tuple(
                p for p in funding.pool.contributors or ()
                if comparison == "PRODUCER_ONLY" and p.role == "maker"
            )
            pool = funding.pool.model_copy(update={"contributors": donors or None})
            funding = funding.model_copy(update={"pool": pool})
        if funding and funding.pool and not self.booking and not any(self.prices):
            pool = funding.pool.model_copy(update={"contributors": None})
            funding = funding.model_copy(update={"pool": pool})
        ranking: Ranking = (
            "NOW" if comparison == "IMMEDIATE" else
            "ROTATE" if comparison == "ROTATION" else "HORIZON"
        )
        self.prepay = Prepayment(funding, ranking, schedule.skip_month) if funding else None
        self.lookback = funding.lookback if funding else 0
        self.funded: FundingMonth | None = None
        self.calibration: list[Calibration] = []
        self.order = order
        income = 2 * spec.income * (10000 - spec.demand_cut_bps) // 10000
        self.protect = 3 * terms.price
        if funding:
            self.protect += (order.forecast.horizon - 1) * max(0, self.protect - income)
        self.buyer_limit = econ.buyer_limit(terms.price, self.booking) if econ else 0
        self.buyer_share = Decimal(econ.buyer_bps if econ else 0).scaleb(-4)
        if comparison == "PRODUCER_ONLY":
            self.buyer_share = Decimal(0)
        rules = spec.routing
        self.sharing = rules.sharing
        enabled = (
            policy.anticipate
            and comparison != "REACTIVE"
            and rules.substitute
            and terms.price >= terms.raw + terms.wage + terms.freight
        )
        for k, forecast in enumerate(schedule.predicted):
            if funding:
                factor = (
                    schedule.calibration[k] if schedule.calibration else calibrate(funding, [])
                )
                if comparison == "UNCALIBRATED":
                    factor = replace(factor, factor=Decimal(1), limited=False)
                if comparison == "PRIOR_ONLY":
                    factor = calibrate(funding, [])
                self.calibration.append(factor)
            self.decisions.append(BackupDecision(0, 0, 0, 0, []))
            if not enabled:
                self.plans.append([])
                continue
            # Only the warning for this opening and the *last close* are visible.
            # Keep these assignments fixed in the intact-equipment control.
            warning = expected = policy.limits(k + 1, warning=True)
            booked = schedule.reserved[k]
            if k and policy.remember:
                previous = policy.limits(k)
                flex = fees.selection.stability.observed(k, 12)
                expected = [
                    min(
                        expected[i],
                        previous[i],
                        booked[i] + flex[i] if booked[i] + flex[i] < forecast[i] else 3,
                    )
                    for i in range(12)
                ]
            urgent = [order.tiers(i, k + 1, q)[1] for i, q in enumerate(forecast)]
            quota = order.forecast.max_extra
            if econ:
                claims, slots = backup_market(forecast, booked, expected, quota, urgent)
                first = max(0, k - fees.selection.lookback)
                decision = choose_backups(
                    econ,
                    claims=claims,
                    slots=slots,
                    warning=warning,
                    neighbors=rules.neighbors,
                    prices=self.prices,
                    margin=terms.price - terms.raw - terms.wage - terms.freight,
                    price=terms.price,
                    history=(schedule.reference or [])[first:k],
                    factor=self.calibration[k].factor if funding else None,
                    blind=comparison == "BLIND",
                    fixed=volume_match(claims, slots, rules.neighbors, len(forecast))
                    if comparison == "UNFILTERED" else None,
                )
                self.decisions[k] = decision
                self.plans.append([BackupOrder(q.buyer, q.maker, 1) for q in decision.selected])
            else:
                self.plans.append(
                    assign_backups(forecast, booked, expected, rules.neighbors, quota, urgent)
                )
        self.lines: list[Emergency] = []
        self.room: list[int] = []

    def _confirm(
        self,
        k: int,
        wallets: list[int],
        free: list[int],
    ) -> list[int]:
        assert self.prepay and self.sharing
        t = self.terms
        requested = self.schedule.reserved[k]
        predicted = self.schedule.predicted[k]
        buyers, makers = [], []
        for i, old in enumerate(self.accounts):
            safe = wallets[i] - self.sharing.floor(t.price, wallets[i]) - self.protect
            work = max(requested[i], predicted[i]) * (t.raw + t.wage)
            buyers.append(old.buyer.change + max(0, safe))
            makers.append(old.maker.change + max(0, free[i] - work))
        outlook = None
        if self.prepay.pool:
            blocked = self.prepay.pool.policy.blocked(k + 1)
            # Temporary inaccessibility above protected balances, at this cutoff only.
            if blocked:
                ratio = Decimal(10000 - blocked).scaleb(-4)
                for amounts in (buyers, makers):
                    for i, value in enumerate(amounts):
                        amounts[i] = (value * ratio).quantize(Decimal("1e-8"), rounding=ROUND_FLOOR)
            # Known limits and money only. Actual failures arrive after confirmation.
            rate = Decimal(0) if self.comparison == "EXTERNAL" else self.rate
            budget = 0 if self.comparison == "ZERO_BUDGET" else self.settings.rush_budget
            slots = []
            for i, account in enumerate(self.accounts):
                work = max(requested[i], predicted[i]) * (t.raw + t.wage)
                spare = max(0, free[i] - work) + self.credit[i] + account.maker.change
                available = min(Decimal(budget), spare)
                slots.append(min(self.rush_limit, int(available / rate)) if rate
                             else self.rush_limit)
            outlook = Outlook(
                predicted, (self.schedule.reference or [])[max(0, k - self.lookback):k],
                t.price - t.raw - t.wage, t.freight, self.rate, slots,
            )
        self.funded, decision = self.prepay.confirm(
            month=k + 1,
            calibration=self.calibration[k],
            requested=requested,
            predicted=predicted,
            protected=[self.order.tiers(i, k + 1, n)[1] for i, n in enumerate(predicted)],
            plan=self.decisions[k],
            buyer_room=buyers,
            maker_room=makers,
            share=self.buyer_share,
            booking=self.booking,
            work=t.raw + t.wage + t.freight,
            outlook=outlook,
        )
        self.decisions[k] = decision
        self.plans[k] = [BackupOrder(q.buyer, q.maker, 1) for q in decision.selected]
        return [line.reserved for line in self.funded.lines]

    def _collect(
        self,
        index: int,
        cash: list[int],
        wallets: list[int],
        free: list[int],
        standby: list[int],
    ) -> None:
        """Invoice the named parties before demand, equipment and sale proceeds are known."""
        assert self.sharing
        t = self.terms
        customer = [Decimal(0)] * 12
        if self.funded and self.funded.pool:
            for donor in self.funded.pool.donors:
                i = donor.line - 1
                if donor.role == "maker":
                    cash[i] -= donor.deposit
                    free[i] -= donor.deposit
                else:
                    wallets[i] -= donor.deposit
        for item in self.plans[index]:
            customer[item.buyer - 1] += item.planned * self.prices[item.maker - 1]
        for i, old in enumerate(self.accounts):
            booked = self.schedule.reserved[index][i]
            primary = self.booking * booked
            work = max(booked, self.schedule.predicted[index][i]) * (t.raw + t.wage)
            line = self.funded.lines[i] if self.funded else None
            spendable = wallets[i] - self.sharing.floor(t.price, wallets[i]) - self.protect
            buyer = collect(
                old.buyer,
                line.buyer_charge if line else (primary + customer[i]) * self.buyer_share,
                spendable if line else min(self.buyer_limit, spendable),
            )
            maker = collect(
                old.maker,
                line.maker_charge if line else (primary + self.prices[i] * standby[i])
                * (1 - self.buyer_share),
                free[i] - work,
            )
            if line and (buyer.due or maker.due):
                raise AssertionError("unpaid booking reached settlement")
            self.accounts[i] = Allocation(buyer, maker)
            cash[i] -= maker.draw
            wallets[i] -= buyer.draw
            free[i] -= maker.draw

    def open(
        self,
        index: int,
        cash: list[int],
        due: list[int],
        owned: list[int],
        buffer: int,
        arrivals: list[int],
        wallets: list[int] | None = None,
    ) -> list[int]:
        """Pay before the primary market and return its per-line volume limits."""
        t = self.terms
        reserved = self.schedule.reserved[index]
        free = [max(0, cash[i] - due[i] - buffer - owned[i] * t.storage) for i in range(12)]
        if self.prepay:
            assert wallets is not None
            reserved = self._confirm(index, wallets, free)
        standby = [0] * 12
        for route in self.plans[index]:
            standby[route.maker - 1] += route.planned
        econ = self.settings.economics
        if econ:
            assert wallets is not None
            self._collect(index, cash, wallets, free, standby)
        # The pre-opening choices and non-refundable invoices are now frozen.
        flex = self.schedule.flexible[index] if self.schedule.flexible is not None else [3] * 12
        installed = [3] * 12 if self.comparison == "INTACT" else self.settings.limits(index + 1)
        return_due = bool(
            econ and econ.refund_every and self.comparison != "RETAINED"
            and ((index + 1) % econ.refund_every == 0 or index + 1 == len(self.plans))
        )
        self.lines = []
        self.room = []
        limits = []
        for i, a in enumerate(arrivals):
            available = free[i]
            row = finance(
                installed=installed[i],
                booked=reserved[i],
                flexible=flex[i],
                orders=a,
                available_cash=available,
                working_cost=t.raw + t.wage,
                budget=0 if self.comparison == "ZERO_BUDGET" else self.settings.rush_budget,
                rate=self.rate,
                credit=self.credit[i],
                external=self.comparison == "EXTERNAL",
                change=self.accounts[i].maker.change,
                advance_units=econ.advance_units if econ else 1,
            )
            if econ:
                change = row.credit + row.paid - self.credit[i] - row.cash_draw
                refund = row.credit if return_due else Decimal(0)
                self.accounts[i] = release(self.accounts[i], change, refund)
                row = replace(row, credit=row.credit - refund)
            self.credit[i] = row.credit
            cash[i] -= row.cash_draw
            retained = reserved[i] - row.broken
            self.lines.append(
                replace(
                    row,
                    standby=standby[i],
                    standby_cost=self.prices[i] * standby[i],
                    standby_lost=max(0, retained + standby[i] - installed[i]),
                )
            )
            cap = retained + row.granted
            limits.append(cap)
            self.room.append(max(0, available - row.cash_draw - min(a, cap) * (t.raw + t.wage)))
        return limits

    def dispatch(
        self,
        index: int,
        output: Output,
        cash: list[int],
        wallets: list[int],
        arrivals: list[int],
    ) -> tuple[Output, IncidentMonth]:
        """Exercise named orders on leftovers after current buyers, before stockpiling."""
        t = self.terms
        assert self.sharing
        cost = t.raw + t.wage + t.freight
        before_wages = [w - output.sales[i - 1].sold * t.wage for i, w in enumerate(wallets)]
        spendable = [w - self.sharing.floor(t.price, w) for w in before_wages]
        stock = output.remaining
        routes = []
        for planned in self.plans[index]:
            i, j = planned.buyer - 1, planned.maker - 1
            buyer, maker = self.lines[i], self.lines[j]
            # Each matching edge is one indivisible lot. Record the first
            # binding constraint, without counting one refusal multiple times.
            booked = (
                self.funded.lines[j].reserved if self.funded else self.schedule.reserved[index][j]
            )
            retained = booked - maker.broken
            status: AssignmentStatus
            if buyer.physical_denied + buyer.unfunded <= buyer.received:
                status = "NOT_NEEDED"
            elif maker.installed <= retained + maker.made:
                status = "EQUIPMENT"
            elif (maker.physical_denied or maker.unfunded
                  or maker.installed <= arrivals[j] + maker.made):
                status = "LOCAL"
            elif stock < 1:
                status = "STOCK"
            elif self.room[j] < cost:
                status = "MAKER"
            elif spendable[i] < t.price:
                status = "BUYER"
            else:
                status = "DELIVERED"
            quantity = int(status == "DELIVERED")
            routes.append(replace(planned, delivered=quantity, status=status))
            self.lines[i] = replace(buyer, received=buyer.received + quantity)
            self.lines[j] = replace(maker, made=maker.made + quantity)
            stock -= quantity
            self.room[j] -= cost * quantity
            spendable[i] -= t.price * quantity
            wallets[i] -= t.price * quantity
            cash[j] += (t.price - cost) * quantity
            wallets[(j + 1) % 12] += t.wage * quantity
        total = aggregate(self.lines)
        if total.made != total.received or stock < 0 or min(spendable) < 0:
            raise AssertionError("invalid advance transfer")
        audit = None
        if econ := self.settings.economics:
            audit = EconomicMonth(
                sorted(econ.outages(index + 1, warning=True)),
                [] if self.comparison == "INTACT" else sorted(econ.outages(index + 1)),
                self.decisions[index],
                self.accounts.copy(),
                combine(self.accounts),
                self.funded,
            )
            billed = audit.totals.maker.fee + audit.totals.buyer.fee
            if self.funded and self.funded.pool:
                billed += self.funded.pool.spent
            booked = (
                sum(r.reserved for r in self.funded.lines) if self.funded
                else sum(self.schedule.reserved[index])
            )
            if billed != total.standby_cost + self.booking * booked:
                raise AssertionError("booking expenses do not reconcile")
        return replace(
            output, remaining=stock, produced=output.produced + total.made
        ), IncidentMonth(routes, self.lines, total, audit)
