"""Проверка учебного календаря № 42 без сервера, БД и пользовательских счетов."""

from decimal import Decimal
from pathlib import Path

from cooperative_clearing.modules.clearing.stress.joint import JointExperiment, compare_joint


def main() -> None:
    request = Path(__file__).with_name("booking-reserve.json")
    report = compare_joint(JointExperiment.model_validate_json(request.read_bytes()))
    stress = report.forecast_stress
    assert stress and stress.pool
    issued = stress.issued
    assert issued.economics and issued.economics.funding
    fund = issued.economics.funding.pool
    assert fund and fund.deposited == fund.spent + fund.closing
    payers = issued.economics.totals
    assert not payers.buyer.due and not payers.maker.due
    assert payers.buyer.paid + payers.maker.paid + fund.spent == issued.costs.booking

    # Учитываем только один вариант, поскольку каждый ведёт отдельный баланс.
    plan = next(t for t in report.trials if t.mode == "RESERVED")
    balance = Decimal(0)
    print("Месяц   Начало   Взносы   Оплата   Остаток")
    for row in plan.timeline:
        assert row.incident and row.incident.economics
        funding = row.incident.economics.funding
        assert funding and funding.pool
        month = funding.pool
        assert month.opening == balance
        assert 0 <= month.spent <= month.budget <= balance
        assert sum(d.deposit for d in month.donors) == month.deposited
        assert sum(c.paid for c in month.claims) == month.spent
        assert all(c.paid in (0, c.shortfall) for c in month.claims)
        balance += month.deposited - month.spent
        assert month.closing == balance
        if month.deposited or month.spent:
            print(f"{row.month:5} {month.opening:9.2f} {month.deposited:7}"
                  f" {month.spent:8.2f} {balance:9.2f}")
    assert balance == fund.closing

    print("Вариант                 Партий   Ценность")
    for name, outcome in (
        ("Рабочий план", issued),
        ("Без накопления", stress.pool.no_pool),
        ("Оценка на месяц", stress.pool.immediate),
        ("Ротация", stress.pool.rotation),
    ):
        print(f"{name:23} {outcome.produced:6} {outcome.value:10.2f}")

    for point in stress.pool.cancellation:
        if point.months in (1, 6, 12, 24):
            print(f"Месяц выплаты {point.month}, срок {point.months} мес., "
                  f"прогноз {point.estimated:.6f}, разница ценности {point.realized:.2f}")
    reasons = ", ".join(plan.objections or ()) or "отсутствуют"
    print("Возражения для RESERVED", reasons)
    print("Рекомендация", report.recommended)


if __name__ == "__main__":
    main()
