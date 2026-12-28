# Production readiness

Статус: обязательный checklist перед реальными хозяйственными операциями.

## Перед проведением клиринга 1.1.0

- [ ] На копии узла пройдены миграция 0040, проверка журнала и [аудит локальных расчётов](clearing_algorithm.md#сверка-на-копии-узла). Каждый спорный результат получил решение контролёра.
- [ ] Утверждены единицы, правила приёмки, погашения остатка, лимиты и порядок компенсации. Политика 1.1.0 утверждена независимо.
- [ ] Проверены [контрольные примеры](clearing_remediation_plan.md) и параллельная сверка без списаний. Согласованы первичные документы, выписки, события и экспорт.
- [ ] Перед межузловым запуском пройдены длительная потеря связи после подписи, перезапуск координатора при отправке, подтверждённая отмена и повторная доставка на трёх независимых узлах.

## Governance and legal

- [ ] Пилотная юрисдикция и юридическая форма утверждены.
- [ ] Все open decisions, блокирующие feature, имеют подписанную policy.
- [ ] Паи, поручительство, protected amount и взыскание юридически проверены.
- [ ] Электронные и бумажные формы допустимы для своих операций.
- [ ] Privacy/retention и права субъектов утверждены.
- [ ] Appeal, external dispute и stop-pilot procedure утверждены.

## Domain safety

- [ ] Все инварианты ТЗ покрыты DB constraints и/или transaction tests.
- [x] Нет float в количестве, оценке и покрытии ([evidence](implemented_slice_31.md)).
- [x] Партия прослеживается до права, исполнения и получателя ([evidence](implemented_slice_32.md)).
- [x] Нет двойного выпуска, погашения, резервирования и execution ([evidence](implemented_slice_33.md)).
- [x] Доменное изменение, signed event и outbox фиксируются или откатываются
  вместе; worker restart сохраняет exactly-once receipt
  ([evidence](implemented_slice_41.md)).
- [x] Protected amount и solidarity contour недоступны взысканию.
- [x] Каждая critical command канонического software registry имеет
  actor/role/scope/evidence/exposure (112 событий:
  economic finality [Slice 34](implemented_slice_34.md),
  recovery/break-glass/custody [Slice 35](implemented_slice_35.md),
  role administration [Slice 36](implemented_slice_36.md),
  sanctions/crisis [Slice 37](implemented_slice_37.md),
  node authority/key lifecycle [Slice 38](implemented_slice_38.md)).
- [x] Appeal и compensation проверены end-to-end ([evidence](implemented_slice_30.md)).
- [x] Reserve status использует только physical verified evidence и bounded snapshot age ([evidence](implemented_slice_10.md)).
- [x] Crisis mandate имеет dual control, mandatory review, expiry, maximum end и safe state ([evidence](implemented_slice_10.md)).
- [x] Rationing сохраняет protected minimum, exact stock bound и не создаёт debt/reputation ([evidence](implemented_slice_10.md)).
- [x] Paper forms имеют unique serial/checksum/expiry, independent record и reconciliation ([evidence](implemented_slice_10.md)).
- [x] Anti-fraud signal сохраняет объяснимые факты/пороги, не принимает автоматическое обвинение и требует независимый evidence-backed review ([evidence](implemented_slice_19.md)).
- [x] Active anti-fraud HOLD исполняется в offer/quote/purchase/share-exposure командах и снимается только после `CLEARED` ([evidence](implemented_slice_19.md)).
- [x] Marketplace offer/quote/purchase имеют явного cooperative owner, включая команды global node roles ([evidence](implemented_slice_19.md)).
- [x] Все классы злоупотреблений раздела 24.5 имеют versioned rule и положительный/отрицательный синтетический regression-сценарий ([evidence](implemented_slice_21.md)).
- [ ] Для каждого антифрод-правила есть репрезентативный пилотный dataset, утверждённая частота ложных срабатываний и drift review.
- [x] Admin console разделяет User, Member, Membership, Organization и Node ([evidence](implemented_slice_22.md)).
- [x] Клиринговый cycle проходит freeze/preview/dispute/finalize/reconcile ([evidence](implemented_slice_7.md)).
- [x] Clearing proof и participant statements воспроизводимы ([evidence](implemented_slice_7.md)).
- [x] Active external node имеет owner, named roles и действующий trust contract ([evidence](implemented_slice_11.md)).
- [x] Bilateral node limits и node bond ограничивают внешнюю exposure ([evidence](implemented_slice_11.md)).
- [x] Quarantine, revoke и контролируемое восстановление узла проверены end-to-end ([evidence](implemented_slice_11.md)).
- [x] Federated offer search проверяет подпись, home node и freshness ([evidence](implemented_slice_13.md)).
- [x] Landed cost воспроизводима, а estimated logistics явно отделена ([evidence](implemented_slice_13.md)).
- [x] Goods/logistics reservation saga имеет expiry и компенсации ([evidence](implemented_slice_13.md)).
- [x] Inter-node prepare не превышает bilateral exposure ([evidence](implemented_slice_14.md)).
- [x] Commit certificate требует approvals всех affected home nodes ([evidence](implemented_slice_14.md)).
- [x] Pending local apply и reconciliation восстановлены после сбоя ([evidence](implemented_slice_14.md)).

## Security

- [ ] Threat model и independent security review завершены.
- [ ] Production keys сгенерированы и разделены по назначению.
- [x] Private keys/secrets отсутствуют в Git/images/plain backup ([evidence](implemented_slice_40.md)).
- [x] Local auth, revoke, TOTP step-up и scoped break-glass протестированы ([evidence](implemented_slice_20.md)); WebAuthn остаётся отдельным gate.
- [x] Release/package/event signatures имеют independent test vectors ([evidence](implemented_slice_15.md), [evidence](implemented_slice_11.md)).
- [ ] Critical/high findings закрыты или formal accepted risk подписан.
- [ ] Incident drill key compromise выполнен.

## Resilience

- [x] Узел устанавливается без Интернета и публичного registry ([evidence](implemented_slice_15.md)).
- [x] Production startup требует signed bundle, pinned policy и `--no-build --pull never`; demo/hardened transition fail-closed ([evidence](implemented_slice_28.md)).
- [ ] Полный restore на резервном оборудовании укладывается в RTO.
- [ ] RPO подтверждён измерением и сверкой событий.
- [x] FULL backup включает DB, blobs, manifest, trust data и verified release ([evidence](implemented_slice_16.md)).
- [x] Update, interrupted update, signed application/schema rollback и FULL restore испытаны ([evidence](implemented_slice_16.md), [evidence](implemented_slice_44.md)).
- [x] Paper forms и последующий независимый ввод испытаны локально и в federation epoch ([evidence](implemented_slice_10.md), [evidence](implemented_slice_11.md)).
- [x] Offline export/import/simulation/conflict/apply drill завершён на integration-стенде ([evidence](implemented_slice_11.md)).
- [x] Federation не является обязательной runtime-зависимостью local critical path ([evidence](implemented_slice_11.md)).
- [x] Локальная критическая операция не зависит от доступности outbox worker;
  crash до worker commit и конкурентный restart проверены
  ([evidence](implemented_slice_41.md)).

## Quality

- [ ] CI release gates зелёные на конкретном commit.
- [ ] Migration с предыдущего production release проверена.
- [x] Каждый bundle квалифицирует одну Linux-платформу, явно исключает вторую
  архитектуру и проверяет platform всех образов и Docker host
  ([evidence](implemented_slice_39.md)).
- [x] Clearing golden/property/permutation tests зелёные ([evidence](implemented_slice_17.md)).
- [x] Concurrency tests выполнены многократно ([evidence](implemented_slice_17.md)).
- [x] OpenAPI compatibility report принят как инженерный gate ([evidence](implemented_slice_17.md)).
- [ ] Browser/device/accessibility matrix пройдена.
- [ ] Capacity test выполнен на минимальном host.
- [ ] Нет flaky critical tests.

## Operations

- [ ] Назначены оператор, security admin, backup custodian и on-call contacts.
- [ ] Dashboards/alerts работают без внешнего Интернета (изолированный code-level gate: [Slice 46](implemented_slice_46.md); target-host evidence не приложен).
- [ ] Runbooks доступны локально и на бумаге.
- [ ] Clock, disk, UPS и certificate monitoring работают (code-level baseline: [Slice 29](implemented_slice_29.md); реальный ИБП и target host не проверены).
- [ ] Support и escalation обучены без доступа к production secrets.
- [ ] Диагностический bundle проверен на отсутствие PII/secrets (bounded implementation: [Slice 29](implemented_slice_29.md); независимый privacy review не приложен).
- [ ] SBOM, licenses, image digests и release signature опубликованы локально.

## Pilot evidence

- [x] На синтетических данных проверены [адаптация прогноза, бронь, авансы и выбор запасной линии](requirements_traceability.md#проверка-прогноза-и-бронирования). Для добровольного фонда выполнены [112 опытов](booking_reserve.md#что-показали-испытания) с проверкой движения средств, ограничений вкладчиков и последствий отмены.
- [ ] Для конкретного кооператива сверены журналы предупреждений и остановок, цены бронирования и срочного расширения, доступность сырья и средств в момент оплаты. [Месячный разбор](evidence_templates/pilot_monthly_report.md#проверка-решения-о-бронировании) отделяет прогноз от последствий по закрытым наблюдениям.
- [ ] До решения о фактическом сборе участники согласовали сроки, ограничения нагрузки, способ учёта и судьбу неиспользованных средств. Проверены случаи ухудшения положения отдельных участников и проигрыша простой ротации. Пример в симуляторе сам по себе не подтверждает согласие на платёж.

- [x] На моделях проверены [совместные дефолты и дефицит общего резерва](collective_reserve.md). В PostgreSQL проверены конкурентное распределение, удержание, выплата, освобождение и перенос остатка при смене политики.
- [x] Проверены [размер фонда и последовательные кризисы](adaptive_reserve.md) на синтетических данных. В PostgreSQL проверены изменение цели до утверждения взноса, сохранение принятых назначений и распределение при новых пределах.
- [x] На синтетических календарях проверены [возраст просрочки, перенос долга и средств, повторный кризис при восстановлении](prolonged_distress.md). Выполнена сверка остатков в течение 12 периодов.
- [x] Проверены [согласование графика и доступ к отсрочке](debt_workout.md), просрочка на этапе подтверждения, кассовые ограничения и последствия смены поставщика в синтетической сети.
- [x] Проверены [сопоставимость предложений, расход мощности и перенос просрочки](demand_optimization.md) в локальном закрытом расчёте и на синтетических сетях.
- [x] Проверены [общая загрузка, остаток после товарных прав, затраты и перенос риска на следующие месяцы](production_planning.md).
- [x] Проверены [возврат сырья, пополнение, разделение источников финансирования и устойчивость дополнительных заказов на трёх периодах](production_cycle.md).
- [x] Смоделированы [внутренние цепочки, покупательная способность и срывы после аванса](internal_supply.md).
- [x] Проверены [транши, удержание, приёмка части заказа, взносы и восстановление выпуска](staged_recovery.md) на синтетических календарях.
- [x] На синтетических календарях проверены [резерв восстановления, замена цепочек и повторные срывы](production_continuity.md).
- [x] Для [12 и 24 месяцев](production_resilience.md) сопоставлены одинаковые группы, размеры резерва, темп пополнения, распределение заказов, срывы подряд и недостаток денег у покупателей. На отдельных примерах проверены общие звенья и платежи в последний день месяца.
- [ ] До применения прогноза сверить реальные поступления и срок действия бюджета, объёмы по общим звеньям, сроки замены и предел взносов за весь горизонт. Подтвердить правила на двух еженедельных сверках без списаний.
- [ ] Согласовать источники и пределы безвозвратной помощи, подтверждение свободной мощности каждого запасного поставщика и порядок действий при повторной потере сырья.
- [ ] Согласовать реальные договоры на внутренние работы, порядок возврата и возобновления поставок. Проверить задержки и частичное исполнение на данных пилота.
- [ ] Подтвердить возможность повторной поставки и возврата аванса при срыве, условия реального финансирования и учёт восстановления оборудования.
- [ ] Подтвердить реальный график работы, нормы, источники цен, полномочия собственника и доступность ресурсов при одновременных планах разных операторов.
- [ ] Сверить дополнительный выпуск, общие ресурсы, фактические поступления и потери за границей горизонта на данных пилота. Согласовать допустимую потерю поступлений до практического применения.
- [ ] Для пилота утверждены применимость дополнительных графиков, полномочия сторон и параметры допуска. Измерены доля взаимозаменяемых предложений и последствия для поставщиков, потерявших заказ.
- [ ] Согласованы добровольность и форма взносов, порядок внешней сверки, ошибочных и частичных переводов, пределы и доступ к доказательствам. Проведена проверка нескольких шоков без восстановления запаса на реальном календаре.
- [ ] Обоснованы диапазоны цели и пределов, горизонт и число волн. При задержке фактических взносов сверены остаток, дефицит и срок восстановления. Подтверждено решение уполномоченных лиц.
- [ ] Проверены реальные личные запасы и доходы, сроки восстановления, объём исключённых сделок и последствия паузы для поставщиков. Отдельно согласованы основания ограничения отсрочек и пересмотра графика.
- [x] Проверены [расчёт адресной потребности и динамических пределов](liquidity_limits.md), конкурентные подтверждения и запрет потери подписанных бюджетов при откате 0041.
- [ ] Определены источники покрытия, утверждены личные бюджеты, сроки и вес влияния. Проверены совместные остановки, стоимость отклонённых поставок и пересмотр решений на данных пилота.

- [x] Проверены [добровольная оценка встречной закупки и календарь рисков](payment_dependencies.md), разграничение доступа и чувствительность каскадов на девяти модельных сетях.
- [ ] Утверждён доступ к платёжным связям. В двух контрольных циклах установлены фактические альтернативы поставок и источники платежей, разобраны ложные и пропущенные предупреждения.
- [x] На синтетических данных выполнены [сравнение способов зачёта, стресс-сценарии и расчёт 10 000 строк](clearing_stress.md).
- [ ] Утверждены знаменатели OD-020, правила переноса просрочки и методика измерения кассового разрыва. Два расчёта на первичных документах сверены контролёром без проведения.
- [ ] На целевом оборудовании проверены полный цикл с базой и подписями, предельное время, устойчивость поставок и обслуживание остатка при остановке зачёта.
- [ ] Ручной процесс пройден до software rollout.
- [ ] Реальные роли выполнили training scenarios.
- [ ] Условия остановки и rollback пилота известны участникам.
- [ ] Метрики не создают скрытый social score.
- [ ] Независимый аудитор получил read-only evidence access.
- [ ] Первый restore и crisis drill назначены до запуска.

## Решение

Production readiness review создаёт подписанный протокол с release id, node,
списком evidence, открытыми residual risks, сроком следующего review и людьми,
принявшими решение. Checkbox без evidence link не считается выполненным.

## Текущее доказательство Slice 11

Code-level gates, миграции, signed package flow, role separation, paper forms и
изолированный restore drill пройдены. Это не переводит систему в production:
по-прежнему открыты юридические policies, независимый security review, FULL
restore с recovery custodians, измерение RTO/RPO, capacity/accessibility matrix,
подписанный offline release bundle и шестимесячный пилот. Checkbox внешнего
процесса нельзя закрыть результатом unit/integration-теста.
## Текущее доказательство Slice 12

Инженерный baseline observability, protected metrics/snapshot, capacity runner,
automated DOM accessibility checks и PII-free production evidence pack проверен.
Штатные gates: backend 129 тестов и 78,41% coverage, frontend 103 теста и 83,08%
statement coverage, OpenAPI 228 paths, deployed stack и signed journal зелёные.
Подробности: [implemented_slice_12.md](implemented_slice_12.md).

Локальный smoke `500` запросов, `424,258 RPS`, `p95=51,839 ms` не закрывает
capacity checkbox на минимальном целевом host. Automated DOM audit не закрывает
ручную browser/device/screen-reader matrix. Security review, legal review,
FULL restore с custodians и фактический шестимесячный pilot остаются внешними
обязательными критериями. Формы подписываемых решений находятся в
[evidence_templates](evidence_templates/production_readiness_decision.md).
## Текущее доказательство Slice 14

Межузловой prepare/commit/apply проверен на трёх независимых PostgreSQL, включая
недоступный при commit узел, same-certificate recovery и точную reconciliation.
Ruff, strict mypy, 158 backend tests с 75,16% coverage, 115 frontend tests,
typecheck/build и отдельный acceptance зелёные. Подробности:
[implemented_slice_14.md](implemented_slice_14.md).

Это закрывает только три отмеченных инженерных инварианта inter-node clearing.
Юридические, организационные, security, target-host и pilot checkbox остаются
открытыми и требуют внешних подписанных evidence.
## Текущее доказательство Slice 15

Signed offline bundle проверяет Ed25519 manifest, полный filesystem inventory,
content ID четырёх runtime-образов, SBOM и license policy до `docker load`.
Девять tamper tests зелёные. Чистый узел с пустыми volumes установлен и
проверен с `--pull never --no-build`; подробности:
[implemented_slice_15.md](implemented_slice_15.md).

Закрыты только два отмеченных инженерных checkbox. Использованный ключ был
одноразовым и удалён. Production key ceremony, ручное решение по 160
`review_required` лицензиям, remote CI на конкретном commit, update/rollback,
security review, target-host и pilot evidence остаются открытыми.
## Текущее доказательство Slice 16

FULL backup теперь требует и encrypted recovery material, и verified exact
release; PostgreSQL ACL, DB, blobs, schema и journal входят в проверяемый
контур. Independent restore и destructive restore завершены. Faultpoint после
migration автоматически вернул previous release, а повторный update прошёл.
Подробности: [implemented_slice_16.md](implemented_slice_16.md).

Закрыты только два отмеченных инженерных checkbox. RTO/RPO на резервном
оборудовании, power-loss drill, migration разных production schemas, production
keys/custodians и внешние security/legal/pilot evidence остаются открытыми.
## Текущее доказательство Slice 17

OpenAPI baseline и два snapshots совпадают для 298 операций. Триста
детерминированных clearing graphs прошли permutation/bounds/conservation.
Migration 0017 -> 0018, допустимый downgrade и re-upgrade сохранили node и
identity state. После исправления найденной зависимости теста от порядка данных
три полных concurrency rounds дали 21 + 21 + 21 passed; journal содержит 556
последовательных проверенных событий. Подробности:
[implemented_slice_17.md](implemented_slice_17.md).

Отмечены только три инженерных checkbox. Remote CI на конкретном commit,
фактический previous production release, длительная flaky history, target host,
manual accessibility и внешние security/legal/pilot evidence остаются
открытыми.
## Текущее доказательство Slice 19

Объяснимые anomaly signals, независимый evidence-backed review и active HOLD
проверены на PostgreSQL. Marketplace records имеют явного cooperative owner;
межкооперативная offer/quote/intent цепочка допустима, но каждый объект
проверяется в собственном scope. Populated migration cycle завершён без `NULL`
и orphan references. Ruff, strict mypy, 174 backend tests, отдельный
трёхузловой acceptance, 144 frontend tests, production build, OpenAPI
compatibility и живой RU/EN desktop/mobile light/dark browser smoke зелёные.
Подробности: [implemented_slice_19.md](implemented_slice_19.md).

Это закрывает только первый набор инженерных контролей. Полное versioned
покрытие раздела 24.5 добавлено в Slice 21; policy calibration на реальных
данных, privacy/security/legal review, manual accessibility matrix и пилотные
решения остаются открытыми.

## Текущее доказательство Slice 20

TOTP seed зашифрован отдельным node secret, server-side step-up имеет expiry,
replay и brute-force controls. Recovery и break-glass требуют двух разных
персональных сотрудников, сохраняют подписанные события, а аварийная роль имеет
отдельный source/scope/expiry и исчезает из действующей сессии после отзыва.
Backend, frontend и populated migration cycle проверены; подробности:
[implemented_slice_20.md](implemented_slice_20.md).

Это закрывает только инженерную проверку local auth/TOTP/break-glass. WebAuthn,
production key ceremony, независимый security review, физическое учение с
реальными сотрудниками и formal accepted risks остаются открытыми checkbox.
## Текущее доказательство Slice 21

Алгоритм `2.0.0` связывает каждый запуск с SHA-256 манифеста и версией
`synthetic-v2.0.0`. Все 13 классов раздела 24.5 представлены 15 объяснимыми
правилами; девять новых правил имеют положительные и отрицательные проверки.
Каталог API и RU/EN интерфейс показывают покрытие, реакцию и явный
`production_approved=false`. PostgreSQL integration подтверждает хранение
манифеста, signed event, реальный `HOLD` и независимое снятие ограничения.
Подробности: [implemented_slice_21.md](implemented_slice_21.md).

Этот результат закрывает инженерное versioned покрытие, но не пилотную
калибровку. Реальный размеченный dataset, утверждённый false-positive rate,
monitoring drift, privacy/legal review и независимое adversarial тестирование
остаются открытыми checkbox перед хозяйственным production.

## Текущее доказательство Slice 22

Организация, участник, membership, учётная запись и узел выведены в пять
отдельных административных реестров. Server-side cooperative scope применяется
к спискам, overview и командам. Status transitions сохраняют историю, а
отключение User атомарно отзывает активные сессии. Migration `0029`, generated
OpenAPI и проверки описаны в [implemented_slice_22.md](implemented_slice_22.md).

Отмечено только инженерное разделение сущностей. Массовый импорт и
service-client lifecycle впоследствии закрыты на code-level в Slice 23 и 24.
Юридические процедуры выхода, обучение реальных ролей, независимый security
review и юридически сложные transfer/succession cases остаются открытыми production gates.

## Текущее доказательство Slice 23

Безопасный ввод участников реализован как проверяемый workflow: ручное создание требует явного решения при совпадении имени, а массовый CSV проходит staging, dry run, независимое утверждение и повторную проверку перед атомарным применением. Сервер проверяет cooperative scope, постоянные роли, optimistic version и idempotency; открытые identifiers и исходный CSV не сохраняются.

Revision `0030_safe_member_intake`, OpenAPI, backend integration-тесты и
component-тесты интерфейса входят в кодовое доказательство. Service-client
lifecycle впоследствии закрыт на code-level в Slice 24. Процедура merge
подтверждённых дубликатов, независимый security review, обучение операторов,
целевая нагрузка и юридическое утверждение процедур остаются открытыми
production gates.

## Текущее доказательство Slice 24

Внешние программы отделены от человеческих учётных записей. Permanent manager
создаёт versioned request, другой permanent `SECURITY_ADMIN` с персональным
member и TOTP step-up принимает решение. Credentials выдаются один раз и
хранятся как hash; machine tokens revocable/source-bound, проверяют owner,
scope, network, expiry и PostgreSQL rate limit. Suspend/revoke не меняют human
sessions. Revision `0031`, OpenAPI, runtime cleanup, demo, API и RU/EN GUI
описаны в [implemented_slice_24.md](implemented_slice_24.md).

Checkpoint подтверждён `207` backend-тестами, `170` frontend-тестами, production build, Ruff, strict mypy по `205` source files, симметрией `774` RU/EN keys, циклом миграции `0031 -> 0030 -> 0031`, `alembic check`, Compose network audit и живым `OPERATIONAL` Docker-узлом. Браузерная проверка RU/EN и light/dark не выявила console errors.

Это code-level доказательство не закрывает независимый review proxy trust
boundary, secret storage внешней программы, фактические allowlists, incident
rotation drill, target-host capacity, обучение владельцев и юридическое
утверждение подключений. Эти checkbox требуют подписанных внешних evidence.
## Текущее доказательство Slice 25

Подтверждённые чистые дубликаты теперь проходят отдельный evidence case, независимое решение постоянного `SECURITY_ADMIN` с TOTP и повторную fail-closed проверку всех ссылок. Source не удаляется; `MERGED -> survivor` mapping, signed events, audit и idempotency сохраняют происхождение identity. Revision `0032`, OpenAPI, demo и RU/EN GUI описаны в [implemented_slice_25.md](implemented_slice_25.md).

Checkpoint Slice 25 подтверждён `215` backend-тестами, `173` frontend-тестами, production PWA build, Ruff, strict mypy по `208` source files, симметрией `846` RU/EN message keys и `396` system values, циклом миграции `0031 -> 0032 -> 0031 -> 0032`, `alembic check` и живым `OPERATIONAL` Docker-узлом на revision `0032_member_duplicate_merge`. В браузере проверены demo-case, RU/EN, light/dark и отсутствие console errors.

Code-level gate duplicate merge закрывается только для одной организации и карточки без хозяйственной истории. Реальные процедуры переноса паёв, долгов, поручительств, сделок, санкций, репутации, межкооперативной identity и наследования остаются внешними production gates. Перед production требуется независимый review миграции/pg_catalog scan, обучение операторов на blocked cases и подписанный регламент ошибочного объединения и восстановления.

## Текущее доказательство Slice 26

Процедура выхода и преемственности реализована как fail-closed containment: немедленное отключение доступов, versioned snapshot, независимое персональное решение постоянного `SECURITY_ADMIN` с TOTP, подписанные события и отсутствие универсального переноса экономических связей. Revision `0033`, OpenAPI, demo и RU/EN GUI описаны в [implemented_slice_26.md](implemented_slice_26.md).

Checkpoint подтверждён `235` backend-тестами (`1 deselected`), backend coverage `78.02%`, `176` frontend-тестами, production PWA build, Ruff, strict mypy по `253` source files, симметрией `923` RU/EN message keys и `401` system values, циклом миграции `0032 -> 0033 -> 0032 -> 0033`, `alembic check` и живым `OPERATIONAL` Docker-узлом на revision `0033_member_continuity`. В браузере проверены демодело, RU/EN, light/dark и отсутствие console errors.

Это доказательство не закрывает внешний legal gate: правила наследования паёв, долгов, поручительств, активных сделок и межузловых обязательств остаются обязательным условием реальной эксплуатации.

## Текущее доказательство Slice 27

Аварийная передача физического хранения привязана к подтверждённому делу
смерти или недееспособности. Партии немедленно удерживаются, независимый
контролёр прикладывает адресуемые по содержимому доказательства пересчёта,
постоянный `SECURITY_ADMIN` выполняет независимое решение с TOTP, а новый
постоянный хранитель принимает ответственность лично. До личной приёмки
старое назначение сохраняется; расхождение блокирует процесс и не исправляет
количество автоматически. Паи, долги, роли, репутация и право собственности
не наследуются этим процессом.

Checkpoint подтверждён `241` backend-тестом (`1 deselected`) и coverage
`77.80%`, `180` frontend-тестами в `65` файлах и coverage `82.00%` statements /
`70.97%` branches / `75.10%` functions / `87.84%` lines, production PWA build,
Ruff, strict mypy по `258` Python-файлам, побайтным равенством OpenAPI и
симметрией `1016` RU/EN message keys и `401` system values. Чистая схема прошла
цикл `0033 -> 0034 -> 0033 -> 0034` и `alembic check`. Живой Docker-узел имеет
статус `OPERATIONAL`, worker `RUNNING` и revision `0034_custody_continuity`.
В браузере проверены демодело, RU/EN, light/dark, локализация динамических
демозначений, контраст предупреждения о прежнем хранителе и отсутствие console
errors.

Это code-level доказательство не решает наследование имущества и не заменяет
юридически утверждённый регламент действий при смерти или недееспособности.
Перед реальной эксплуатацией остаются обязательными внешний legal review,
обучение персонала и независимое учение с физическим пересчётом и подписанными
актами.

## Текущее доказательство Slice 28

Аудит обнаружил несовпадение `production`/`prod`: прежний production wrapper оставлял runtime в `dev`, а update/evidence guards могли не включиться. Исправление вводит один executable environment contract, сохраняет режим в `.env`, требует signed offline bundle, independently obtained key, expected release и pinned license-policy hash, загружает только проверенные образы и запускает Compose с `--no-build --pull never`.

Demo configuration, известные demo credentials и PostgreSQL marker `demo_data_loaded=true` блокируют production. Отдельный DB guard запрещает обход wrapper через ручные Compose variables. Update и evidence scripts используют тот же canonical resolver; dirty override в production запрещён. Доказательства: [implemented_slice_28.md](implemented_slice_28.md).

Checkpoint: `244 passed, 1 deselected`, backend coverage `77.81%`, Ruff, strict mypy по `258` файлам, `29` script tests, shell/PowerShell syntax, `alembic check`, compatible exact-mirror OpenAPI и живой `OPERATIONAL` demo-узел после `start.bat demo`.

Закрыт только code-level deployment invariant. Подписанный readiness protocol, production key ceremony, назначенные реальные custodians, независимые security/legal reviews, target-host RTO/RPO/capacity, accessibility matrix и полевой pilot остаются открытыми внешними checkbox.

## Текущее доказательство Slice 29

Реализованы локальные readiness API/GUI/metrics, минутный host probe,
автоматический marker завершённой backup, зашифрованный диагностический пакет,
автономная проверка его inventory/checksums и персональный audit скачивания.
Windows start/stop smoke, 41 script tests, backend unit/integration, frontend
component/typecheck и OpenAPI compatibility подтверждают инженерный baseline.
Подробности: [implemented_slice_29.md](implemented_slice_29.md).

Локальный checkpoint: `249 passed, 1 deselected`, backend line coverage
`77.29%`, Ruff, strict mypy по `262` файлам; 66 frontend test files / 186 tests
и coverage `81.82%` statements / `70.77%` branches / `75.08%` functions /
`87.48%` lines; production PWA build; 21 critical tests; migration
`0033 <-> 0034`; signed journal verification; OpenAPI 363 exact mirror и
трёхузловой acceptance. Browser smoke подтвердил RU/EN без смешения языков,
light/dark, desktop/mobile без overflow и обновление старой PWA-вкладки.

Ошибки исполняемого CI-контракта исправлены локально, но remote workflow на
этих изменениях ещё не запускался. Поэтому checkbox **CI release gates зелёные
на конкретном commit** остаётся открытым и не подменяется локальным прогоном.

Operations checkbox остаются открытыми до проверки на конкретном Linux host с
реальным диском, службой времени, ИБП/NUT и сертификатами. Диагностический
checkbox требует независимого просмотра privacy owner; организационные роли,
runbooks на бумаге, support training, RTO/RPO и pilot evidence также не могут
быть закрыты результатом автоматических тестов.

## Текущее доказательство Slice 30

На локальном полном Docker-стенде 28 июля 2026 года подтверждены миграция
`0035`, полный compensation lifecycle, детерминированный повторный seed,
атомарный расчёт, signed journal, RU/EN и desktop/mobile participant UI. Полный
backend checkpoint: `251 passed, 1 deselected`, coverage `82.94%`; frontend:
`67` файлов, `189` тестов, typecheck и production build; OpenAPI: `367`
совместимых операций и точное зеркало.

Этот checkbox закрывает code-level end-to-end, а не общую production readiness.
Пункты legal/governance, независимый security review, проверенный restore с
RTO/RPO, целевой Linux host и полевой pilot остаются открытыми и не могут быть
закрыты локальным тестом разработчика.

## Текущее доказательство Slice 41

Deferred PostgreSQL constraint не позволяет зафиксировать signed event без
ровно одной NODE signature и одной canonical outbox row. Worker crash до commit
полностью откатывает receipt/status, а два конкурентных worker-а после restart
создают одну квитанцию. Populated migration cycle и рабочий узел с 434 событиями
проверены; подробности: [implemented_slice_41.md](implemented_slice_41.md).

Это закрывает инженерный критерий 127, но не внешний production review,
target-host power-loss, remote CI на конкретном release и решение о будущем
внешнем broker adapter.

## Текущее доказательство Slice 42

Браузерный draft имеет отдельную non-authoritative schema, сохраняется только в
IndexedDB, изолирован по `user_id`, истекает через семь дней и не отправляется
автоматически после reconnect. Полный frontend gate прошел `202` теста,
typecheck и production PWA build. На рабочем Docker-узле save, reload и review
оставили журнал на `434` событиях. Подробности:
[implemented_slice_42.md](implemented_slice_42.md).

Это закрывает инженерный критерий 128. Физическая потеря пользовательского
устройства, очистка браузерного профиля и защита самого endpoint остаются
эксплуатационными рисками; IndexedDB не заменяет серверный журнал или backup.

## Текущее доказательство Slice 43

Критерий 129 закрыт исполняемым software gate: backup, independent restore drill
и destructive restore используют один read-only verifier журнала, node/MFA keys
и всех evidence blobs. Живой узел прошёл `434` events, `55/55` evidence records,
`3/3` MFA factors и orphan `0`; isolated DATA_ONLY drill восстановил schema
`0038`, 149 таблиц и 47 файлов с `ok=true`.
Синтетический FULL backup той же точки дополнительно прошёл signed release
verification/load и independent restore; одноразовый release private key удалён.

Production release key/media, независимая установка реального recovery material, target-host
RTO/RPO и внешняя security/custodian ceremony остаются открытыми внешними gates и
не подменяются локальным инженерным доказательством.

## Текущее доказательство Slice 45

Найденный при rollback drill адресный gap закрыт revision
`0039_participant_address_events`. Пользовательские create/update/archive теперь
атомарно фиксируют state, реальный signed event, NODE signature, canonical outbox,
audit и idempotent response. База отдельно запрещает новую tracked mutation без
нового event UUID.

Интеграция проверяет idempotency, optimistic conflict, privacy, ownership,
audit-failure rollback, работу без worker и прямой unsigned UPDATE. AST gate
удерживает три адресных события в critical assurance registry; журнал и Alembic
прошли отдельные regression gates. Подробности:
[implemented_slice_45.md](implemented_slice_45.md).

Это закрывает обнаруженный code-level разрыв, но не внешний privacy/legal review
реальных правил хранения адресов и телефонов.

## Текущее доказательство Slice 46

Acceptance 131 проверяется в отдельном Docker-проекте с четырьмя internal
сетями и заблокированным TEST-NET egress. Одноразовый read-only operator probe
штатно меняет bootstrap-пароль, получает защищённые snapshot, host readiness и
Prometheus metrics, проверяет bounded local logs и формирует redacted JSON.

PowerShell и Bash прогоны на 2026-07-29 завершились `PASSED` на schema `0039`;
оба LF checksum-манифеста прошли `sha256sum -c`. Подробности:
[implemented_slice_46.md](implemented_slice_46.md).

Operations checkbox остаётся открытым: нужны target-host evidence, реальный ИБП,
назначенные люди, утверждённые retention/alert procedures и полевое учение.
