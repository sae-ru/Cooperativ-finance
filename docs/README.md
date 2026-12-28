# Индекс проектной документации

## С чего начать

| Моя задача | Что открыть | Что смогу проверить |
|---|---|---|
| Понять идею за пять минут | [Обзор](../README.md) и [концепция](concept.md) | Почему погашение долга и поступление денег различаются |
| Провести первую сделку | [Урок на 15 минут](user-guide/first-lesson.md) и [руководство со снимками экрана](user_guide.md) | Кто подтвердил поставку и сколько принято |
| Потренироваться без узла | [Тренажёр](user-guide/practice.html) | Как на остаток влияют приёмка, спор, лимит и поступления. Скачайте HTML и откройте в браузере |
| Провести занятие в группе | [Концепция для печати](../Concept_cooperative_clearing_full_risks.docx) и [практикум в Word](../Uchebnoe_posobie_kooperativnyj_kliring.docx) | Как разобрать один пример с позиций всех трёх участников |
| Сверить расчёт | [Алгоритм](clearing_algorithm.md), [операции](clearing_operations.md) и [график погашения](debt_workout.md) | Основание долга, предел зачёта и ближайший платёж |
| Проверить устойчивость | [Ликвидность](liquidity_limits.md), [повторный выпуск](production_cycle.md) и [кризисы на 12–24 месяца](production_resilience.md) | Где закончится сырьё, кому не хватит денег, что изменит замена поставщика |
| Проверить прогноз и бронь | [Занятие с ответами](user-guide/booking-workshop.md), [запрос](examples/booking-reserve.json) и [справочник](booking_reference.md) | Как сменить поставщика, вернуть аванс, ограничить добровольный взнос и оценить отмену места |

[Рабочее ТЗ](../TZ_cooperative_clearing_crisis_resilient.md) задаёт требования к системе. [План и результаты проверок](clearing_remediation_plan.md) показывают, какие решения реализованы и что пока исследуется. [Архив](archive/README.md) хранит исходные редакции для сравнения.

## Порядок чтения разработчика

1. [Архитектура](architecture.md)
2. [Границы модулей](module_boundaries.md)
3. [Доменная модель](domain_model.md)
4. [Модель данных](data_model.md)
5. [Транзакции и события](transaction_event_model.md)
6. [Каталог событий](event_catalog.md)
7. [API](api.md)
8. [Архитектура GUI](gui_architecture.md)
9. [План разработки](development_plan.md)
10. [Стратегия тестирования](testing_strategy.md)

## Архитектура и протоколы

- [Архитектура системы](architecture.md)
- [Границы модулей](module_boundaries.md)
- [Доменная модель](domain_model.md)
- [Модель данных](data_model.md)
- [Транзакции и события](transaction_event_model.md)
- [Каталог событий](event_catalog.md)
- [API и ошибки](api.md)
- [Офлайн-протокол](offline_protocol.md)
- [Клиринговый алгоритм](clearing_algorithm.md)
- [План устранения концептуальных и расчётных проблем клиринга](clearing_remediation_plan.md)
- [Экономическая устойчивость, 14 сценариев и нагрузка на 10 000 обязательств](clearing_stress.md)
- [Ликвидность, системная значимость участников и динамические лимиты](liquidity_limits.md)
- [Коллективный резерв ликвидности и совместный дефолт](collective_reserve.md) · [ADR-0020](decisions/ADR-0020-collective-reserve.md)
- [Динамическая цель фонда и последовательные кризисы](adaptive_reserve.md) · [ADR-0021](decisions/ADR-0021-adaptive-reserve.md)
- [Длительная просрочка и кризис во время пополнения фонда](prolonged_distress.md) · [ADR-0022](decisions/ADR-0022-prolonged-distress.md)
- [Графики погашения, частичный допуск и встречный спрос](debt_workout.md) · [ADR-0023](decisions/ADR-0023-debt-workout.md)
- [Мощность производителей, встречные заказы и риск переноса кризиса](demand_optimization.md) · [ADR-0024](decisions/ADR-0024-demand-optimization.md)
- [Производственный план и последствия за три периода](production_planning.md) · [ADR-0025](decisions/ADR-0025-production-planning.md)
- [Повторные заказы, воспроизводство ресурсов и оборотные средства](production_cycle.md) · [ADR-0026](decisions/ADR-0026-production-cycle.md)
- [Внутренние поставки и покупательная способность](internal_supply.md) · [ADR-0027](decisions/ADR-0027-internal-supply.md)
- [Транши, частичная приёмка и восстановление выпуска](staged_recovery.md) · [ADR-0028](decisions/ADR-0028-staged-recovery.md)
- [Резерв восстановления, замена поставщиков и повторные срывы](production_continuity.md) · [ADR-0029](decisions/ADR-0029-production-continuity.md)
- [Устойчивость производства и повторные кризисы на 12–24 месяца](production_resilience.md) · [ADR-0030](decisions/ADR-0030-production-resilience.md)
- [Взаимное страхование, пополнение обеспечения и очередь доплат](mutual_insurance.md) · [ADR-0032](decisions/ADR-0032-mutual-insurance.md)
- [Достаточность фонда и влияние взносов на платежи](insurance_premiums.md) · [ADR-0033](decisions/ADR-0033-insurance-premiums.md)
- [Прогноз ликвидности, личный резерв и совместные дефициты](liquidity_forecast.md) · [ADR-0034](decisions/ADR-0034-liquidity-forecast.md)
- [Согласованное управление сырьём, спросом и страховыми взносами](production_coordination.md) · [ADR-0035](decisions/ADR-0035-production-coordination.md)
- [Передача оплаченных запасов, замена поставщиков и личные пределы потерь](redistribution.md) · [ADR-0036](decisions/ADR-0036-redistribution.md)
- [Компенсации, покупательная способность и распределение дополнительной выгоды](gain_sharing.md) · [ADR-0037](decisions/ADR-0037-gain-sharing.md)
- [Адаптивный резерв и интересы покупателей, производителей и страхового фонда](adaptive_sharing.md) · [ADR-0038](decisions/ADR-0038-adaptive-sharing.md)
- [Отложенный спрос, возврат заказов и стоимость замораживания средств](deferred_demand.md) · [ADR-0039](decisions/ADR-0039-deferred-demand.md)
- [Приоритет заказов, срочный спрос, новые покупатели и ценность ожидания](order_priority.md) · [ADR-0040](decisions/ADR-0040-order-priority.md)
- [Прогноз спроса, резервирование мощности и возврат старых заказов](demand_forecast.md) · [ADR-0041](decisions/ADR-0041-demand-forecast.md)
- [Резкие изменения спроса, стоимость мощности и ошибки прогноза](forecast_errors.md) · [ADR-0042](decisions/ADR-0042-forecast-errors.md)
- [Автоматический выбор прогноза и объёма брони по линиям](forecast_selection.md) · [ADR-0043](decisions/ADR-0043-forecast-selection.md)
- [Когда менять прогноз и что делать при отказе в срочном месте](forecast_stability.md) · [ADR-0044](decisions/ADR-0044-forecast-stability.md)
- [Перенос заказов до аварии, отказ брони и оплата расширения](production_incidents.md) · [ADR-0045](decisions/ADR-0045-production-incidents.md)
- [Выбор запасных поставщиков, общие объекты, расходы и возвраты](backup_economics.md) · [ADR-0046](decisions/ADR-0046-backup-economics.md)
- [Калибровка выгоды, проверка средств и добровольная оплата брони](booking_funding.md) · [ADR-0047](decisions/ADR-0047-booking-funding.md)
- [Добровольный фонд бронирования, очередь и последствия отмены](booking_reserve.md) · [ADR-0048](decisions/ADR-0048-booking-reserve.md)
- [Связь этапов 27–34, параметры и разбор возражений](booking_reference.md) · [Повторяемая проверка сценариев](testing_strategy.md#воспроизведение-расчётов-бронирования)
- [Кто покрывает убыток и что останется при повторном срыве](loss_coverage.md) · [ADR-0031](decisions/ADR-0031-loss-coverage.md)
- [Встречные закупки и раннее предупреждение каскадных неплатежей](payment_dependencies.md)
- [Лимиты отсрочки, компенсации, выдача и восстановление расчёта](decisions/ADR-0016-trade-risk-and-reserves.md)
- [Операционный контур клиринга](clearing_operations.md)
- [Подключение внешнего узла](node_onboarding.md)
- [Ответственность внешнего узла](node_liability_policy.md)
- [Федеративный поиск и логистика](federated_catalog_search.md)
- [Межузловой клиринг](inter_node_clearing.md)
- [Подписанный офлайн-релиз](release_runbook.md)
- [Изменение и разделение протокола](protocol_fork_policy.md)
- [ADR](decisions/README.md)

## Правила хозяйственной системы

- [Юридическая модель](legal_model.md)
- [Бухгалтерская совместимость](accounting_model.md)
- [Паи и ответственность](share_liability_model.md)
- [Связанные лица](related_parties_policy.md)
- [Солидарная помощь](solidarity_policy.md)
- [Контекстная надёжность](reputation_policy.md)
- [Санкции и апелляции](sanctions_appeals_policy.md)
- [Модель угроз](threat_model.md)
- [Безопасность и ключи](security.md)
- [Кризисный протокол](crisis_protocol.md)

## Интерфейс

- [Архитектура GUI](gui_architecture.md)
- [Административный интерфейс](admin_console.md)
- [Дизайн-система](design_system.md)
- [Пользовательские сценарии](user_scenarios.md)
- [Бумажные формы](paper_forms.md)

## Эксплуатация и разработка

- [Развёртывание](deployment.md)
- [Резервное копирование и восстановление](recovery_runbook.md)
- [Наблюдаемость](observability.md)
- [Стратегия тестирования](testing_strategy.md)
- [План разработки](development_plan.md)
- [Пилот](pilot_runbook.md)
- [Реализованный Slice 1](implemented_slice_1.md)
- [Реализованный Slice 2](implemented_slice_2.md)
- [Реализованный Slice 3](implemented_slice_3.md)
- [Реализованный Slice 4](implemented_slice_4.md)
- [Реализованный Slice 5](implemented_slice_5.md)
- [Реализованный Slice 6](implemented_slice_6.md)
- [Реализованный Slice 7](implemented_slice_7.md)
- [Реализованный Slice 8](implemented_slice_8.md)
- [Реализованный Slice 9](implemented_slice_9.md)
- [Реализованный Slice 10](implemented_slice_10.md)
- [Реализованный Slice 11](implemented_slice_11.md)
- [Инженерный baseline Slice 12](implemented_slice_12.md)
## Начать здесь / Start here

- [Концепция / Concept](concept.md)
- [Руководство пользователя / User guide](user_guide.md)
- [Безопасность учётной записи / Account security](user-guide/account-security.md)
- [Установка / Deployment](deployment.md)
- [Архитектура / Architecture](architecture.md)
- [Интерфейс / Interface architecture](gui_architecture.md)
- [Языковые файлы / Language files](../lang/README.md)
- [Реализованный Slice 13](implemented_slice_13.md)
- [Реализованный Slice 14](implemented_slice_14.md)
- [Реализованный Slice 15](implemented_slice_15.md)
- [Реализованный Slice 16](implemented_slice_16.md)
- [Реализованный Slice 17](implemented_slice_17.md)
- [Реализованный Slice 18: кабинет пайщика и сквозной обмен](implemented_slice_18.md)
- [Реализованный Slice 19: объяснимая проверка аномалий](implemented_slice_19.md)
- [Реализованный Slice 20: локальная MFA и аварийный доступ](implemented_slice_20.md)
- [Реализованный Slice 21: полный версионированный антифрод-контур](implemented_slice_21.md)
- [Реализованный Slice 22: раздельный административный реестр](implemented_slice_22.md)
- [Реализованный Slice 23: безопасный ввод участников](implemented_slice_23.md)
- [Реализованный Slice 24: жизненный цикл внешних интеграций](implemented_slice_24.md)
- [Реализованный Slice 25: безопасное объединение дубликатов](implemented_slice_25.md)
- [Реализованный Slice 26: контролируемый выход и преемственность](implemented_slice_26.md)
- [Реализованный Slice 27: аварийная непрерывность физического хранения](implemented_slice_27.md)
- [Реализованный Slice 28: fail-closed production deployment](implemented_slice_28.md)
- [Реализованный Slice 29: локальная готовность узла и безопасная диагностика](implemented_slice_29.md)
- [Реализованный Slice 30: финальная компенсация из личного паевого резерва](implemented_slice_30.md)
- [Реализованный Slice 31: точная десятичная арифметика интерфейса](implemented_slice_31.md)
- [Реализованный Slice 32: сквозная прослеживаемость товарного исполнения](implemented_slice_32.md)
- [Реализованный Slice 33: exactly-once для хозяйственных активов](implemented_slice_33.md)
- [Реализованный Slice 34: подписанная цепочка ответственности](implemented_slice_34.md)
- [Реализованный Slice 35: ответственность за полномочия и физическую сохранность](implemented_slice_35.md)
- [Реализованный Slice 36: персональная ответственность за роли](implemented_slice_36.md)
- [Реализованный Slice 37: санкции и кризисные решения](implemented_slice_37.md)
- [Реализованный Slice 38: ответственность внешнего узла](implemented_slice_38.md)
- [Реализованный Slice 39: платформенный контракт офлайн-релиза](implemented_slice_39.md)
- [Реализованный Slice 40: проверяемое отсутствие открытых секретов](implemented_slice_40.md)
- [Реализованный Slice 41: атомарное событие и outbox](implemented_slice_41.md)
- [Реализованный Slice 42: безопасные офлайн-черновики браузера](implemented_slice_42.md)
- [Реализованный Slice 43: проверяемое полное восстановление](implemented_slice_43.md)
- [Реализованный Slice 44: подписанная совместимость и rollback](implemented_slice_44.md)
- [Реализованный Slice 45: сквозная ответственность адресной книги](implemented_slice_45.md)
- [Реализованный Slice 46: локальная наблюдаемость без Интернета](implemented_slice_46.md)
- [Инструкция: локальные офлайн-черновики](user-guide/offline-drafts.md)
- [Шаблоны внешних evidence](evidence_templates/production_readiness_decision.md)
- [Production readiness](production_readiness.md)
- [Правила разработки с ИИ](ai_development_rules.md)
- [Стандарты кодирования](coding_standards.md)
- [Трассировка требований](requirements_traceability.md)
- [Открытые решения](open_decisions.md)

## Правило актуальности

Изменение инварианта, формата подписи, предела ответственности или правила
конфликта требует ADR, миграции или новой версии протокола и теста. История
решений не переписывается задним числом.

## Актуальное инженерное дополнение Slice 45

- [Сквозная ответственность адресной книги](implemented_slice_45.md)

## Актуальное инженерное дополнение Slice 46

- [Локальная наблюдаемость без Интернета](implemented_slice_46.md)
