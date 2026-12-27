# Architecture Decision Records

ADR фиксирует необратимые или дорогие технические решения. Принятый ADR не
переписывается: изменение создаёт новый ADR со ссылкой `Supersedes`.

| ADR | Решение | Статус |
|---|---|---|
| [0001](ADR-0001-modular-monolith.md) | модульный монолит | Accepted |
| [0002](ADR-0002-postgresql-stateful-core.md) | PostgreSQL как stateful core | Accepted |
| [0003](ADR-0003-state-and-signed-journal.md) | состояние плюс signed journal | Accepted |
| [0004](ADR-0004-transactional-outbox.md) | transactional outbox | Accepted |
| [0005](ADR-0005-event-package-sync.md) | sync пакетами событий | Accepted |
| [0006](ADR-0006-browser-drafts.md) | браузерный offline только drafts | Accepted |
| [0007](ADR-0007-content-addressed-evidence.md) | content-addressed evidence | Accepted |
| [0008](ADR-0008-deterministic-clearing.md) | чистый детерминированный clearing | Accepted |
| [0009](ADR-0009-local-authentication.md) | локальная идентификация обязательна | Accepted |
| [0010](ADR-0010-cryptographic-baseline.md) | cryptographic baseline | Proposed |
| [0011](ADR-0011-mit-independent-implementation.md) | MIT и независимая реализация | Accepted |
| [0012](ADR-0012-role-based-gui.md) | role-based GUI | Accepted |
| [0013](ADR-0013-member-continuity-containment.md) | containment перед economic succession | Accepted/Proposed |
| [0014](ADR-0014-emergency-custody-continuity.md) | аварийная непрерывность физической сохранности | Accepted |
| [0015](ADR-0015-clearing-allocations.md) | Зачёт по подтверждённым распределениям | Реализовано для проверки |
| [0016](ADR-0016-trade-risk-and-reserves.md) | Лимиты отсрочки, обеспечение, выдача и окончательность расчёта | Реализовано для проверки |
| [0017](ADR-0017-clearing-stress.md) | Модель платёжного риска и проверка качества зачёта | Реализовано для проверки |
| [0018](ADR-0018-demand-and-payment-dependencies.md) | Встречные закупки и раннее предупреждение неплатежей | Реализовано для проверки |
| [0019](ADR-0019-liquidity.md) | Управление ликвидностью и лимиты с учётом влияния на сеть | Реализовано для проверки |
| [0020](ADR-0020-collective-reserve.md) | Коллективный резерв и одновременный дефолт | Реализовано для проверки |
| [0021](ADR-0021-adaptive-reserve.md) | Динамическая цель, лимиты выплат и восстановление после кризисов | Реализовано для проверки |
| [0022](ADR-0022-prolonged-distress.md) | Перенос личных остатков и долгов при длительном кризисе | Реализовано для проверки |
| [0023](ADR-0023-debt-workout.md) | Согласование графика, частичные лимиты и моделирование встречного спроса | Реализовано для проверки |
| [0024](ADR-0024-demand-optimization.md) | Выбор встречных заказов с ограничением потерь поставщиков | Реализовано для проверки |
| [0025](ADR-0025-production-planning.md) | Общие ресурсы, затраты на выпуск и последствия выбора за 84 дня | Реализовано для проверки |
| [0026](ADR-0026-production-cycle.md) | Воспроизводство ресурсов, оборотные средства и повторные заказы | Реализовано для проверки |
| [0027](ADR-0027-internal-supply.md) | Внутренние цепочки, заработок покупателей и срывы после аванса | Реализовано для проверки |
| [0028](ADR-0028-staged-recovery.md) | Транши, частичная приёмка, распределение потерь и восстановление выпуска | Реализовано для проверки |
| [0029](ADR-0029-production-continuity.md) | Резерв восстановления, замена поставщиков и повторные срывы | Реализовано для проверки |
| [0030](ADR-0030-production-resilience.md) | Долгосрочная устойчивость производства и диверсификация поставок | Реализовано для проверки |

Номер не переиспользуется. Шаблон: Context, Decision, Consequences, Validation.
