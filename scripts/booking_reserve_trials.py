"""Compare an accumulated booking reserve with independent, matched cancellation scenarios."""

import argparse
import csv
from decimal import Decimal
from pathlib import Path

from booking_funding_trials import (
    JointReport,
    TypeAdapter,
    cases,
    compare_joint,
    prepaid,
    sensitivity_cases,
    validate,
)


def policy(*, n=6, roles=("maker",), **settings):
    contributors = [
        dict(role=role, line=i, monthly=1, limit=4) for role in roles for i in range(1, n + 1)
    ]
    return dict(
        contributors=contributors, holds=[dict(start=8, months=3)], target=6,
        payout_bps=2500, horizon=12,
    ) | settings


def scenarios():
    for label, spec in cases():
        if label == "shared":
            yield "accumulate", prepaid(spec, pool=policy())
            yield "no_hold", prepaid(spec, pool=policy(holds=None))
            yield "two_donors", prepaid(spec, pool=policy(n=2))
            yield "staggered", prepaid(spec, pool=policy(
                target=16, max_streak=1, n=4,
                holds=[dict(start=m, months=2) for m in (6, 12, 18)],
            ))
            yield "rationed", prepaid(spec, pool=policy(
                target=4, floor=1, payout_bps=500, holds=[dict(start=7, months=9)],
            ))
            yield "mixed", prepaid(
                spec, pool=policy(n=4, roles=("buyer", "maker"), target=12, max_streak=1),
                pledges=[dict(role="buyer", line=11, monthly=2, limit=4)],
            )
            yield "late", prepaid(spec, pool=policy(contributors=[
                dict(role="maker", line=i, monthly=1, limit=3, start=10, through=16)
                for i in range(1, 7)
            ]))
        if label in ("cash_gap", "free", "overlap", "false_alarm"):
            yield label, prepaid(spec, pool=policy(
                n=8, roles=("buyer", "maker"), holds=[dict(start=11, months=5)],
            ))
        if label == "decade":
            yield label, prepaid(spec, pool=policy(
                n=12, roles=("buyer", "maker"), target=24, floor=2, horizon=24, max_streak=1,
                holds=[dict(start=m, months=4) for m in range(7, 120, 10)],
            ))


def sensitivity(scarce=False):
    for label, spec in sensitivity_cases():
        yield label, prepaid(spec, pool=policy(
            roles=("buyer", "maker"), n=8, horizon=24, max_streak=1,
            payout_bps=50 if scarce else 2500,
            holds=[dict(start=m, months=3, blocked_bps=b)
                   for m, b in ((4, 7500), (10, 10000), (17, 9500))],
        ))


def check_reserve(report):
    validate(report)
    s = report.forecast_stress
    p = report.experiment.contingency.economics.funding.pool
    assert not s.pool.no_pool.economics.funding.pool.deposited
    for path in (s.issued, s.pool.no_pool, s.pool.immediate, s.pool.rotation,
                 *vars(s.contingency).values()):
        e = path.economics
        if not e.funding:
            continue
        a = e.funding.pool
        assert a.deposited == a.spent + a.closing
        assert e.totals.buyer.paid + e.totals.maker.paid + a.spent == path.costs.booking
        assert not e.totals.buyer.due and not e.totals.maker.due
    limits = {(c.role, c.line): c for c in p.contributors or ()}
    for trial in report.trials[-4:]:
        balance = Decimal(0)
        cumulative = dict.fromkeys(limits, 0)
        streak = dict.fromkeys(limits, 0)
        for row in trial.timeline:
            ledger = row.incident.economics.funding.pool
            assert balance == ledger.opening
            assert ledger.common == (ledger.affected >= p.min_lines)
            assert ledger.affected == len({q.buyer for q in ledger.claims})
            assert ledger.spent == sum(c.paid for c in ledger.claims)
            assert all(c.paid in (0, c.shortfall) for c in ledger.claims)
            assert all(c.projected == c.effect(p.horizon) for c in ledger.claims)
            assert 0 <= ledger.spent <= ledger.budget <= max(0, balance - p.floor)
            assert ledger.budget * 10000 <= p.target * p.payout_bps
            if not ledger.common:
                assert not ledger.spent
            assert sum(d.deposit for d in ledger.donors) == ledger.deposited
            for d in ledger.donors:
                k = d.role, d.line
                rule = limits[k]
                assert 0 <= d.deposit <= d.allowed <= rule.monthly
                assert d.deposit * 10000 <= ledger.deposited * p.max_share_bps
                assert d.deposit * 10000 <= d.free * p.donor_bps
                if d.deposit:
                    assert rule.start <= row.month <= (rule.through or report.experiment.months)
                    assert not d.resting
                cumulative[k] += d.deposit
                streak[k] = streak[k] + 1 if d.deposit else 0
                assert cumulative[k] == d.cumulative <= rule.limit
                assert streak[k] == d.streak <= p.max_streak
            balance += ledger.deposited - ledger.spent
            assert 0 <= balance == ledger.closing <= p.target
        assert trial.forecast.economics.funding.pool.closing == balance


def run(out, extra=False, scarce=False):
    if extra or scarce:
        out = out / ("scarcity" if scarce else "sensitivity")
    out.mkdir(parents=True, exist_ok=True)
    with (
        (out / "comparison.csv").open("w", encoding="utf-8", newline="") as stream,
        (out / "comparison-ru.csv").open("w", encoding="utf-8-sig", newline="") as compact,
        (out / "balance.csv").open("w", encoding="utf-8", newline="") as ledger,
        (out / "impact.csv").open("w", encoding="utf-8", newline="") as changes,
    ):
        summary, balance, impact = (csv.writer(f, lineterminator="\n")
                                    for f in (stream, ledger, changes))
        brief = csv.writer(compact, delimiter=";", lineterminator="\n")
        summary.writerow([
            "scenario", "seed", "months", "policy", "deposited", "spent", "closing", "peak",
            "shortage_months", "exhausted_months", "rests", "largest_donor", "rescued",
            "cancelled", "avoided", "exposure", "produced", "value", "rush", "recommended",
        ])
        brief.writerow([
            "Опыт", "Номер", "Месяцы", "Собрали", "Оплатили", "Осталось", "Спасено мест",
            "Отменено", "Выпуск", "Прибавка к выпуску без фонда", "Ценность",
            "Разница к плану без фонда", "Разница к оценке на месяц", "Разница к очереди",
            "Выбор",
        ])
        balance.writerow([
            "scenario", "seed", "month", "blocked_bps", "opening", "deposited", "affected",
            "budget", "spent", "closing", "contributors", "rescued", "cancelled", "output",
        ])
        impact.writerow([
            "scenario", "seed", "first_release", "months", "estimated", "realized", "output",
            "rush",
        ])
        for label, spec in (sensitivity(scarce) if extra or scarce else scenarios()):
            print(label, spec.seed, flush=True)
            report = compare_joint(spec)
            check_reserve(report)
            if spec.seed == 42 and label in ("accumulate", "rationed", "staggered"):
                path = out / f"{label}-42.json"
                path.write_bytes(TypeAdapter(JointReport).dump_json(report))
            key = [label, spec.seed, spec.months]
            s = report.forecast_stress
            review = s.pool
            variants = dict(issued=s.issued, no_pool=review.no_pool,
                            immediate=review.immediate, rotation=review.rotation)
            for name, result in variants.items():
                a = result.economics.funding.pool
                summary.writerow([
                    *key, name, a.deposited, a.spent, a.closing, a.peak, a.shortage_months,
                    a.exhausted_months, a.rests, a.largest_donor, a.rescued, a.cancelled,
                    a.avoided, a.exposure, result.produced, result.value, result.costs.rush,
                    report.recommended,
                ])
            a = s.issued.economics.funding.pool
            brief.writerow([
                *key, a.deposited, a.spent, a.closing, a.rescued, a.cancelled, s.issued.produced,
                s.issued.produced - review.no_pool.produced, s.issued.value,
                *(s.issued.value - variants[k].value for k in ("no_pool", "immediate", "rotation")),
                report.recommended,
            ])
            for m in report.trials[-1].timeline:
                b = m.incident.economics.funding.pool
                rescued = sum(bool(c.paid) for c in b.claims)
                balance.writerow([
                    label, spec.seed, m.month, b.blocked_bps, b.opening, b.deposited, b.affected,
                    b.budget, b.spent, b.closing, sum(d.deposit > 0 for d in b.donors),
                    rescued, len(b.claims) - rescued, m.produced,
                ])
            for x in review.cancellation:
                impact.writerow([label, spec.seed, x.month, x.months, x.estimated,
                                 x.realized, x.output, x.rush])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sensitivity", action="store_true")
    mode.add_argument("--scarcity", action="store_true")
    args = parser.parse_args()
    run(args.out, args.sensitivity, args.scarcity)
