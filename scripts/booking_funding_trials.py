"""Replay the 52 stage 32 calendars with bounded, voluntary prepayment."""

import argparse
import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from backup_economics_trials import cases, compare_joint, verify
from production_incident_trials import sensitivity_cases
from pydantic import TypeAdapter

from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, JointReport


def prepaid(spec, **settings):
    body = spec.model_dump()
    revision = body["demand"]["priority"]["forecast"]["revision"]
    policy = revision["selection"]["stability"]["contingency"]
    policy.setdefault("economics", {})["funding"] = settings
    return JointExperiment.model_validate(body)


def validate(report):
    verify(report)
    rule = report.experiment.contingency.economics
    funding = rule.funding
    ceiling = {(p.role, p.line): p for p in funding.pledges or ()}
    stress = report.forecast_stress
    control = stress.contingency
    assert not control.self_funded.economics.funding.donated
    assert not control.invoiced.economics.funding
    for plan in (stress.issued, *vars(control).values()):
        if plan is control.invoiced:
            continue
        fees = plan.economics.totals
        assert not fees.buyer.due and not fees.maker.due
        assert plan.economics.funding.reserved <= plan.economics.funding.requested
    for trial in report.trials[-4:]:
        spent = defaultdict(Decimal)
        for row in trial.timeline:
            audit = row.incident.economics
            f = audit.funding
            assert f.calibration.months == min(row.month - 1, funding.lookback)
            assert 0 <= f.calibration.factor <= 1
            if f.calibration.positive_months < 2:
                assert f.calibration.factor <= Decimal(funding.prior_bps).scaleb(-4)
            assert sum(r.reserved for r in f.lines) == row.forecast.reserved
            given = defaultdict(Decimal)
            received = defaultdict(Decimal)
            if f.pool:
                for claim in f.pool.claims:
                    received["buyer", claim.buyer] += claim.buyer_paid
                    received["maker", claim.maker] += claim.maker_paid
            for gift in f.gifts:
                donor = gift.role, gift.line
                p = ceiling[donor]
                assert p.start <= row.month <= (p.through or report.experiment.months)
                assert gift.amount > 0
                given[donor] += gift.amount
                received[gift.recipient, gift.target] += gift.amount
                spent[donor] += gift.amount
                assert given[donor] <= p.monthly and spent[donor] <= p.limit
            rev = report.experiment.demand.priority.forecast.revision
            for i, (line, entry) in enumerate(zip(f.lines, audit.lines, strict=True), 1):
                assert 0 <= line.reserved <= line.requested <= 3
                primary = Decimal(10 * rev.booking_bps * line.reserved).scaleb(-4)
                for role, bps in (("buyer", rule.buyer_bps), ("maker", 10000 - rule.buyer_bps)):
                    account = getattr(entry, role)
                    assert account.paid == account.fee == getattr(line, role + "_charge")
                    assert not account.due and account.paid <= getattr(line, role + "_room")
                    extra = sum(q.fee for q in audit.decision.selected if getattr(q, role) == i)
                    share = (primary + extra) * Decimal(bps).scaleb(-4)
                    assert account.paid == share - received[role, i] + given[role, i]
        assert sum(spent.values()) == trial.forecast.economics.funding.donated


def run(out, *, sensitivity=False):
    if sensitivity:
        out = out / "sensitivity"
    out.mkdir(parents=True, exist_ok=True)
    with (
        (out / "comparison.csv").open("w", encoding="utf-8", newline="") as stream,
        (out / "comparison-ru.csv").open("w", encoding="utf-8-sig", newline="") as summary,
        (out / "calibration.csv").open("w", encoding="utf-8", newline="") as details,
        (out / "gifts.csv").open("w", encoding="utf-8", newline="") as transfers,
    ):
        writer = csv.writer(stream, lineterminator="\n")
        compact = csv.writer(summary, delimiter=";", lineterminator="\n")
        months = csv.writer(details, lineterminator="\n")
        gifts = csv.writer(transfers, lineterminator="\n")
        writer.writerow([
            "scenario", "seed", "months", "policy", "requested", "reserved", "declined_fees",
            "declined_work", "standby", "made", "booking", "standby_cost", "donated", "unpaid",
            "raw_net", "expected", "produced", "value", "waiting", "lost", "recommended",
        ])
        compact.writerow([
            "Опыт", "Номер", "Месяцы", "Принято основных", "Отклонено основных",
            "Запасных", "Вклад добровольцев", "Долг", "Прогноз", "Прирост к поиску после отказа",
            "Разница к исходной оценке", "Разница к постоянной поправке",
            "Разница к оплате без помощи", "Разница к оплате в долг", "Выпуск", "Ценность", "Выбор",
        ])
        months.writerow([
            "scenario", "seed", "month", "prior_months", "prior_lots", "gross_estimate",
            "gross_realized", "positive_months", "limited", "factor", "requested", "reserved",
            "standby", "made", "expected",
            "donated", "shortfall", "produced",
        ])
        gifts.writerow([
            "scenario", "seed", "month", "donor_role", "donor_line", "recipient_role",
            "recipient_line", "standby", "amount",
        ])
        for scenario, raw in sensitivity_cases() if sensitivity else cases():
            print(scenario, raw.seed, flush=True)
            spec = prepaid(raw, pledges=[
                dict(role="maker", line=1, monthly=2, limit=6),
                dict(role="buyer", line=11, monthly=1, limit=4),
            ])
            report = compare_joint(spec)
            validate(report)
            if spec.seed == 42 and scenario in ("shared", "overlap", "cash_gap"):
                sample = TypeAdapter(JointReport).dump_json(report)
                (out / f"{scenario}-42.json").write_bytes(sample)
            s = report.forecast_stress
            key = [scenario, spec.seed, spec.months]
            for name, plan in {"issued": s.issued, **vars(s.contingency)}.items():
                e, a = plan.emergency, plan.economics
                f, b = a.funding, a.totals
                writer.writerow([
                    *key, name, f.requested if f else "", f.reserved if f else "",
                    f.declined_fees if f else "", f.declined_work if f else "",
                    e.standby, e.made, plan.costs.booking, e.standby_cost,
                    f.donated if f else 0, b.buyer.due + b.maker.due, f.raw_net if f else "",
                    a.expected_net, plan.produced, plan.value, plan.waiting, plan.lost,
                    report.recommended,
                ])
            issued = s.issued
            f = issued.economics.funding
            b = issued.economics.totals
            variants = ("reactive", "uncalibrated", "prior_only", "self_funded", "invoiced")
            compact.writerow([
                *key, f.reserved, f.requested - f.reserved, issued.emergency.standby,
                f.donated, b.buyer.due + b.maker.due, issued.economics.expected_net,
                *(issued.value - getattr(s.contingency, v).value for v in variants),
                issued.produced, issued.value, report.recommended,
            ])
            for row in report.trials[-1].timeline:
                a = row.incident.economics
                f = a.funding
                c = f.calibration
                months.writerow([
                    scenario, spec.seed, row.month, c.months, c.lots, c.expected, c.realized,
                    c.positive_months, c.limited, c.factor,
                    sum(x.requested for x in f.lines), row.forecast.reserved,
                    row.incident.totals.standby, row.incident.totals.made,
                    sum(q.net for q in a.decision.selected), sum(g.amount for g in f.gifts),
                    f.unfunded, row.produced,
                ])
                for g in f.gifts:
                    gifts.writerow([
                        scenario, spec.seed, row.month, g.role, g.line, g.recipient, g.target,
                        g.standby, g.amount,
                    ])


def pledge_stress(out):
    """Vary consent alone, including expiry, delayed entry and a system-wide cash gap."""
    out.mkdir(parents=True, exist_ok=True)
    with (out / "pledges.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([
            "scenario", "seed", "consent", "requested", "reserved", "donated", "unpaid",
            "first_month", "first_month_reserved", "first_month_output", "produced", "value",
        ])
        pair = [
            dict(role="maker", line=1, monthly=2, limit=6),
            dict(role="buyer", line=11, monthly=1, limit=4),
        ]
        for scenario, raw in cases():
            if scenario not in ("shared", "cash_gap") and not (
                scenario == "decade" and raw.seed == 42
            ):
                continue
            for name, donors in (
                ("none", None),
                ("early", [dict(p, through=6) for p in pair]),
                ("late", [dict(p, start=7) for p in pair]),
                ("pair", pair),
                ("distributed", [dict(role=role, line=n, monthly=1, limit=2)
                                 for role in ("maker", "buyer") for n in range(1, 13)]),
            ):
                print(scenario, raw.seed, name, flush=True)
                report = compare_joint(prepaid(raw, pledges=donors))
                validate(report)
                plan = report.trials[-1]
                first = plan.timeline[0]
                month = next((row.month for row in plan.timeline
                              if row.incident.economics.funding.gifts), "")
                a = plan.forecast.economics
                writer.writerow([
                    scenario, raw.seed, name, a.funding.requested, a.funding.reserved,
                    a.funding.donated, a.totals.buyer.due + a.totals.maker.due, month,
                    first.forecast.reserved, first.produced,
                    plan.produced, plan.demand.priority.value,
                ])
                stream.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--pledge-stress", action="store_true")
    mode.add_argument("--sensitivity", action="store_true")
    args = parser.parse_args()
    if args.pledge_stress:
        pledge_stress(args.out)
    else:
        run(args.out, sensitivity=args.sensitivity)
