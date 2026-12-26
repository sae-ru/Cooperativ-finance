# API

Статус: обязательные conventions для OpenAPI `/api/v1`.

## Общие правила

- JSON UTF-8; binary upload выполняется отдельным endpoint;
- snake_case в JSON;
- UUID передаётся строкой;
- UTC timestamp в RFC3339;
- Decimal передаётся строкой, не JSON number;
- количество всегда содержит `value`, `unit_code`, `scale`;
- create/transition endpoints требуют `Idempotency-Key`;
- критические команды возвращают `event_id`;
- клиент не передаёт вычисляемые роли, лимиты или итоговую экспозицию как
  доверенные значения;
- OpenAPI генерируется и проверяется на breaking changes.

## Аутентификация

- короткоживущий access token;
- server-side revocable refresh session;
- CSRF-защита при cookie transport;
- TOTP/WebAuthn step-up для критических ролей;
- service client использует отдельные credentials, scopes и network policy;
- внешний OIDC не является обязательным.

Реализованный локальный контур:

```text
GET    /api/v1/auth/security
POST   /api/v1/auth/totp/enrollment
POST   /api/v1/auth/totp/enrollment/confirm
POST   /api/v1/auth/step-up/totp
DELETE /api/v1/auth/totp

GET/POST /api/v1/admin/account-recoveries
POST     /api/v1/admin/account-recoveries/{id}/decision
GET/POST /api/v1/admin/break-glass
POST     /api/v1/admin/break-glass/{id}/decision
POST     /api/v1/admin/break-glass/{id}/revoke
```

TOTP enrollment возвращает seed и provisioning URI только в ответе создания.
Step-up grant находится в server-side session и не доверяется полю access token.
Recovery и break-glass команды требуют `Idempotency-Key`, reason/evidence,
активный step-up и независимого второго человека. Command `event_id` ссылается
на подписанный node event, а не только на обычную audit-запись. WebAuthn пока не
входит в реализованный OpenAPI и остаётся отдельным production gate.

## Реализованный API внешних программ

Human и machine authentication разделены. `ServiceClient` сначала проходит
административную заявку и независимое решение:

```text
GET  /api/v1/admin/service-clients
GET  /api/v1/admin/service-client-requests
POST /api/v1/admin/service-client-requests
POST /api/v1/admin/service-client-requests/{request_id}/decision
POST /api/v1/admin/service-clients/{client_id}/suspend
POST /api/v1/admin/service-clients/{client_id}/revoke
```

Create/update/rotate/reactivate требуют permanent manager role,
`Idempotency-Key` и versioned state. Decision, suspend и revoke дополнительно
требуют permanent `SECURITY_ADMIN`, персонального member, active step-up и не
допускают self-review. Secret возвращается только при первом успешном create или
rotate decision и никогда не включается в replay response.

```text
POST /api/v1/service-auth/token
GET  /api/v1/service/context
POST /api/v1/service/catalog/search
GET  /api/v1/service/clearing/cycles/{cycle_id}/accounting-export
```

Token endpoint принимает `client_id` и `client_secret`, проверяет credential,
client/cooperative expiry/status, trusted source IP и PostgreSQL rate bucket.
Machine bearer token не принимается в human endpoints. `catalog:read` разрешает
только bounded local/indexed/offline search; `DIRECT` fanout запрещён.
`clearing:accounting:read` возвращает только готовый export своего owner
cooperative. Подробности и эксплуатационные границы:
[implemented_slice_24.md](implemented_slice_24.md).

## Оценка встречного спроса и платёжных зависимостей

Оба запроса выполняют только чтение согласованного снимка на своём узле. Используется POST для передачи параметров в теле. Ответы содержат `data` и `request_id`, заголовок `Cache-Control: private, no-store`. Подписанных событий, резервирования и межузловой рассылки нет.

- `POST /api/v1/federation/catalog/reciprocity` принимает те же параметры, что и `/api/v1/federation/catalog/search`. Личность покупателя определяется сессией с ролью `EXCHANGE_PARTICIPANT` или `NODE_BUSINESS_OPERATOR`. Возвращается список независимых оценок для конкретных версий местного предложения и перевозки. Клиент сверяет `offer_record_id`, `quote_record_id`, полную цену и срок действия. Оценки содержат дополнительный зачёт, остаток и количество собственных местных заказов за 28 суток.
- `POST /api/v1/clearing/policies/{policy_id}/payment-dependencies` доступен ролям `RISK_ADMIN`, `CLEARING_CONTROLLER`, `COOPERATIVE_ADMIN` своего кооператива и глобальному `AUDITOR`. Нужна активная политика версии алгоритма 1.1.0. Обязательны `horizon_days` от 0 до 90 и неотрицательный `buffer` в шаге единицы. Допустимо выбрать одно из двух условий, `stop_largest=true` либо `stop_member` с идентификатором плательщика. При отсутствии обоих условий задерживаются только просрочки и дефолты. Ответ включает момент снимка, единицу, исключённые суммы и календарные показатели участников.

[Формулы, границы применения и воспроизведение](payment_dependencies.md) приведены отдельно.

## Ликвидность и отсрочка

`POST /api/v1/risk/policies` допускает необязательное поле `liquidity` только вместе с `trade_limits`. Пример фрагмента запроса с условными величинами приведён ниже.

```json
{
  "liquidity": {
    "horizon_days": 14,
    "weight_bps": 2500,
    "valid_until": "2030-01-31T20:00:00Z",
    "budgets": {"00000000-0000-4000-8000-000000000001": "60.25"}
  }
}
```

Идентификаторы должны принадлежать активным участникам кооператива. Горизонт от 1 до 90 дней. Вес от 1 до 10 000 базисных пунктов. Неотрицательные суммы в шаге единицы не выше `trade_limits.debt`. Требуются доказательства, ключ идемпотентности и отдельное утверждение через `POST /api/v1/risk/policies/{policy_id}/approval`. В общем списке видны параметры и хеш плана без индивидуальных бюджетов.

`GET /api/v1/risk/policies/{policy_id}/liquidity` выдаёт согласованный снимок для предложенной или активной политики. Доступ разрешён `RISK_ADMIN`, `COOPERATIVE_ADMIN` своего кооператива и глобальному `AUDITOR`. Для политики с планом параметры берутся из подписанных условий, подмена параметрами запроса отклоняется. Для обычной политики с лимитами нужны `horizon_days` и `weight_bps`, допускается общий модельный `common_budget`. Результат пробного расчёта имеет `valid_until=null` и не участвует в решениях. Оба варианта возвращают `Cache-Control: private, no-store`.

В `GET /api/v1/participant/dashboard` поле `trade_positions[].debt_limit` учитывает действующий динамический предел. В этом режиме дополнительно доступны `static_debt_limit`, `liquidity_budget`, `liquidity_required`, `liquidity_deduction`, `liquidity_reason` и `valid_until`. Код `RISK_TRADE_LIQUIDITY_EXCEEDED` означает отказ в новой отсрочке. Связи и расчёты остальных участников не передаются. См. [правило расчёта и сценарии](liquidity_limits.md).

## Коллективный резерв

Базовый путь `/api/v1/risk/policies/{policy_id}/reserve` привязан к действующей политике и её единице оценки. Точные суммы передаются десятичными строками. [Порядок расчёта и ограничения](collective_reserve.md).

- `GET` выдаёт закрытую ведомость, рекомендации по взносам, открытые назначения, историю и расчёт по текущим задержкам. Чтение разрешено локальным `COOPERATIVE_ADMIN` и `RISK_ADMIN` и глобальному `AUDITOR`. Ответ имеет `Cache-Control: private, no-store`.
- Повторяемый параметр `?stop={member_id}&stop={member_id}` задаёт до 200 участников. Активные связи раскрываются до всей компоненты. Модель добавляет остановку к уже имеющимся задержкам. В этом режиме `snapshot_hash` всегда пуст.
- `POST /proposals` доступен `COOPERATIVE_ADMIN`. В теле обязательны `operation` и `evidence_id`. Остальные поля зависят от операции.
- `POST /{proposal_id}/decision` доступен `RISK_ADMIN`. Передать `proposal_hash` из `entries[]`, логический `approve` и собственный `evidence_id`. Отклонение закрывает предложение без движения средств. Для обоих видов команд обязательны `Idempotency-Key` и собственный готовый документ вида `RISK_RESERVE` в том же кооперативе.

| Операция | Дополнительные поля предложения | После утверждения |
|---|---|---|
| `RULES` | `rules` с `target`, `protected_floor`, `member_cap`, `group_cap` и `horizon_days` | Правила действуют до смены версии или политики |
| `FUND` | `member_id`, `amount`, `reference` | Внешний взнос увеличивает баланс |
| `ALLOCATE` | Только актуальный `snapshot_hash` из ведомости без `stop` | Назначены суммы рассчитанного пакета |
| `PAY` | `allocation_id`, `member_id` из `holds[]` и `reference` | Выплата уменьшает баланс и занятый остаток |
| `RELEASE` | `allocation_id` и `member_id` из `holds[]` | Назначение освобождено без списания |

`RISK_RESERVE_STALE` требует обновить ведомость. `RISK_RESERVE_DUPLICATE` означает повтор документа или номера платежа. `RISK_RESERVE_CONFLICT` означает конфликт интересов или совпадение доказательств. Сервер не исполняет внешний платёж.

### Динамическая цель и серия кризисов

Для `RULES` необязательный объект `rules.adaptive` содержит все четыре поля. `future_waves` — целое число от 1 до 12. `target_ceiling`, `member_ceiling` и `group_ceiling` — верхние границы цели и накопительных лимитов в точных шагах единицы. При этом `target` задаёт минимум, `member_cap` и `group_cap` задают базовые пределы. Каждый максимум должен покрывать базовое значение. Максимум участника не превышает групповой, групповой не превышает верхнюю цель. При отсутствии `adaptive` действуют фиксированные правила.

- До включения опции `GET` возвращает `outlook` с максимальным разрывом, группами и числом сценариев. После включения доступен `adjustment` с `peak`, текущим разрывом, запасом, расчётной и допустимой целями, превышением, пределами и двумя частями распределения. `state` принимает `BASE`, `EXTENDED` или `NO_GAIN`. Поле `missing` считается от допустимой цели.
- `GET ?stop={member_id}&waves=3&refill=10.25` моделирует три волны. По умолчанию `waves=1`, `refill=0`. Для 2–12 волн обязательны утверждённые правила и остановка плательщика. Положительное пополнение допустимо только в серии. Оно ограничено точностью единицы и дефицитом до цели перед следующим кризисом.
- `sequence.waves[]` показывает баланс до пополнения, поступление, закрытые назначения, новые выплаты, их дополнительную часть, остаток, пределы, прямые и вторичные неплатежи. `restoration_target` и `restoration_gap` относятся к следующему циклу. `periods_to_restore` — строка с числом периодов, `"0"` при достигнутой цели или `null` при дефиците без поступлений. Это расчёт при неизменной цели без новых выплат.
- В предложении адаптивного `FUND` сервер фиксирует `terms.funding_target`, в `ALLOCATE` — `terms.adjustment`. Условия перепроверяются при утверждении. Сценарии не создают пригодного для записи `snapshot_hash`. [Порядок расчёта](adaptive_reserve.md).

### Долги и личные средства между периодами

В закрытой ведомости `arrears` содержит текущую признанную просрочку. Поля `total`, `over_horizon`, `count` и `members` показывают сумму, часть возрастом от `horizon_days`, число требований и расшифровку по должникам. У каждого должника указаны `member_id`, `amount`, `count`, `oldest_days` и `over_horizon`. Возраст измеряется по исходным срокам в календарных днях UTC.

Запрос `GET ?stop={member_id}&waves=5&freeze=2&relapse=4&refill=10.00` моделирует пять периодов с переносом долга и средств. Участники останавливаются в первых двух периодах и снова в четвёртом.

- `freeze` от 1 до `waves` включает перенос при действующих правилах, выборе плательщика и 2–12 периодах. Ноль оставляет прежний режим.
- `relapse=0` отключает повторный кризис. Положительный номер должен попадать в диапазон от `freeze + 2` до `waves`. `cashless=true` обнуляет собственный начальный запас остановленных групп, `pause_credit=true` исключает будущие отсрочки групп с остатком просрочки. Для этих параметров нужен режим переноса. Обе опции по умолчанию выключены.
- В режиме переноса `distress.periods[]` содержит личные и коллективные остатки, взносы, назначения, помощь, отложенный объём, погашение и остатки прежних и новых долгов. Поле `before_support` показывает задолженность до новой помощи в конкретном периоде. `final_arrears` имеет структуру текущей просрочки. `longest_streak` — самое длительное непрерывное наличие долга у участника в периодах. `relapse_during_recovery` отражает факт повторного шока в процессе пополнения. Цель, дефицит и срок относятся к фонду. В этом режиме `sequence` и `snapshot_hash` пусты. `trial` остаётся независимым одноволновым сравнением.
- Параметры влияют только на чтение. Некорректное расписание отклоняется с HTTP 422. [Алгоритм и границы пробы](prolonged_distress.md).

## Формат успешной команды

```json
{
  "data": {
    "id": "uuid",
    "status": "VERIFIED",
    "version": 3
  },
  "event_id": "uuid",
  "request_id": "uuid"
}
```

## Формат ошибки

```json
{
  "error": {
    "code": "INVENTORY_INSUFFICIENT_AVAILABLE_QUANTITY",
    "message_key": "errors.inventory.insufficient_available_quantity",
    "parameters": {
      "available": "12.000",
      "requested": "15.000",
      "unit_code": "kg"
    },
    "field_errors": [],
    "retryable": false
  },
  "request_id": "uuid"
}
```

Сообщение не раскрывает ключи, SQL, stack trace, персональные данные или
внутреннюю топологию.

## HTTP semantics

| Ситуация | Код |
|---|---|
| успешное чтение/изменение | 200 |
| создание | 201 |
| асинхронная некритичная задача | 202 |
| неверный ввод | 400/422 |
| нет сессии | 401 |
| недостаточно полномочий | 403 |
| объект не найден или скрыт политикой | 404 |
| конфликт состояния/version | 409 |
| нарушен лимит | 422 с domain code |
| rate limit | 429 |
| временная локальная деградация | 503 |

## Конкурентные изменения

Изменяемый ресурс возвращает `version` и ETag. Команда перехода передаёт
`expected_version`. Несовпадение возвращает `AGGREGATE_VERSION_CONFLICT` и
актуальную безопасную сводку.

## Списки и фильтры

- cursor pagination для событий и больших журналов;
- bounded `limit`, по умолчанию 50;
- stable sort с UUID tie-breaker;
- allowlist фильтров и сортировок;
- export является отдельной аудируемой операцией.

## Двухэтапное подтверждение

Критическая операция имеет ресурс approval:

```text
POST /operations/{type}/prepare
POST /approvals/{id}/attest
POST /approvals/{id}/finalize
POST /approvals/{id}/cancel
```

Prepare возвращает неизменяемый summary hash, экспозицию, требуемые роли,
истечение и human-readable preview. Attester не может быть тем же человеком,
если политика требует независимость.

## Вложения

1. Создать upload intent с размером, типом и ожидаемым SHA-256.
2. Передать stream с лимитом размера.
3. Сервер проверяет hash и сохраняет encrypted blob.
4. Команда ссылается на immutable evidence id.

Изменение файла создаёт новый blob id. Download проверяет права и журналируется.

## API modules

Полный перечень endpoints задан разделом 14 ТЗ. Реализация выполняется
вертикальными slices; endpoint не публикуется до domain, authorization,
idempotency, audit, OpenAPI и integration tests.

## Профильные API-контракты

- административный lifecycle: [admin_console.md](admin_console.md);
- операционный клиринг: [clearing_operations.md](clearing_operations.md);
- onboarding и lifecycle узла: [node_onboarding.md](node_onboarding.md);
- ответственность и exposure узла: [node_liability_policy.md](node_liability_policy.md);
- федеративный поиск и логистика: [federated_catalog_search.md](federated_catalog_search.md);
- межузловой клиринг: [inter_node_clearing.md](inter_node_clearing.md).

OpenAPI обязан реализовывать перечисленные там команды и scopes; общие CRUD
endpoints не заменяют state transitions, approvals и audit.

## Реализованный exchange API

Slice 5 публикует scoped чтение сделок, обязательств, исполнений, актов
приёмки, логистики и споров в `/api/v1/exchange`. Команды покрывают предложение
и новую версию сделки, личные подтверждения сторон, предъявление и приёмку
исполнения, открытие и независимое решение спора, explicit overdue scan и
переходы заказа доставки.

Все exchange-команды требуют `Idempotency-Key`. Условия подтверждаются точной
парой `terms_version`/`terms_hash`; изменяемые deal, obligation, fulfillment,
logistics order и dispute требуют `expected_version`. Read endpoints применяют
participant/carrier/cooperative scope и скрывают чужой объект как `404`.
Подробный перечень: [implemented_slice_5.md](implemented_slice_5.md).

## Реализованный bounded risk API

Slice 6 публикует participant- и cooperative-scoped реестры политик, паевых
счетов, append-only взносов, связанных лиц, commitments и liability cases в
`/api/v1/risk`.

Команды покрывают dual-control политику, открытие счёта и взнос, preview всех
лимитов, предложение и личное принятие точного `terms_hash`, освобождение
резерва, независимое решение связанности, открытие и оценку ответственности.
Каждая изменяющая команда требует `Idempotency-Key`; переход существующего
агрегата требует `expected_version`.

Preview не создаёт хозяйственного события. Liability assessment фиксирует
`NOT_EXECUTED` и не меняет баланс пая. Подробный перечень endpoints, roles и
инвариантов: [implemented_slice_6.md](implemented_slice_6.md).

## Реализованный local clearing API

Slice 7 публикует scoped lifecycle в `/api/v1/clearing`: policy, cycles,
frozen input, entries, positions, approvals, evidence-backed disputes, proof,
participant statements и accounting export draft.

Каждая изменяющая команда требует `Idempotency-Key`, а переход существующего
цикла, policy или dispute требует `expected_version`. Preview approval связан с
точными `input_hash` и `result_hash`; finalize повторно принимает `result_hash`
и под PostgreSQL locks проверяет версии frozen obligations. Участник читает
только собственный контур, клиринговые роли действуют в cooperative scope,
глобальный аудитор имеет read-only доступ.

`POST /api/v1/clearing/proofs/verify` пересчитывает canonical hashes и чистый
engine без доверия к сохранённым итогам. Полный lifecycle и перечень endpoints:
[implemented_slice_7.md](implemented_slice_7.md).
## Реализованный disputes and trust API

Slice 8 публикует 27 scoped paths в `/api/v1/trust`: dual-control policy,
дела и ответы, conflict declarations, reasoned decisions, protective measures,
sanctions, independent appeals, атомарные reputation events, контекстный
profile, rehabilitation plans/steps и рабочие очереди аудитора/арбитра.

Каждая команда требует `Idempotency-Key`; переход изменяемого объекта также
требует `expected_version`. Решение ссылается на READY evidence, точную policy
version и actor role assignment. Участник видит свой контур, cooperative roles
ограничены scope, а глобальные `AUDITOR`/`SECURITY_ADMIN` получают read-only
обзор. Активные protective measures исполняются также в identity и bounded-risk
командах, поэтому запрет роли или новой гарантии не является только UI-флагом.

Полный lifecycle, роли и доказательства: [implemented_slice_8.md](implemented_slice_8.md).
## Версионирование

- additive compatible change остаётся в `/api/v1`;
- удаление, смена смысла или типа требует `/api/v2` либо migration window;
- event schema и HTTP API версионируются независимо;
- deprecation содержит дату, замену и offline impact;
- скрытое изменение экономического правила под прежней версией запрещено.

## Реализованный solidarity API

Slice 9 публикует 25 paths в `/api/v1/solidarity`: фонды, кампании и точные bucket balances, обещания, проверенные поступления, приватные заявки, распределения, approval, delivery, жалобы, агрегированные отчёты и рабочие очереди оператора/контролёра. Все 14 команд требуют `Idempotency-Key`; переход существующего объекта дополнительно проверяет `expected_version`, а утверждение распределения - неизменяемый `allocation_hash`.

Read-модель разделяет публичные агрегаты, данные участника и staff scope. Личные evidence refs не попадают в публичные DTO, а campaign report не содержит `recipient_member_id`. Evidence вида `SOLIDARITY_AID` может загрузить активный участник с действующим назначением в кооперативе; доступ к остальным видам evidence не расширен.
## Реализованный crisis/reserves API

Slice 10 публикует 23 paths в `/api/v1/crisis`: versioned reserve targets,
append-only physical snapshots, bounded mandates и reviews, rationing
rules/previews/confirms/cancels, evidence-backed issuance, numbered paper forms,
immutable reports и рабочие очереди оператора/контролёра.

Каждая команда требует `Idempotency-Key`; transitions также проверяют
`expected_version`, а activation/approval/confirm - frozen hash. Истёкший
mandate не даёт capability. Allocation и paper form доступны самому участнику
либо scoped staff. Полный контракт: [implemented_slice_10.md](implemented_slice_10.md).

## Реализация federation API Slice 11

Префикс `/api/v1/federation` содержит 50 paths: applications, responsibility
acceptance, technical challenge, identity verification, independent audit,
activation, trust contracts, bilateral limits, bonds/exposure, incidents,
key rotations, offline epochs, package export/import/simulation/conflicts/apply,
receipts и federation paper forms. Все commands используют `Idempotency-Key`;
state transitions дополнительно требуют version/hash, evidence и независимого
actor там, где это задано доменным правилом.

OpenAPI всего содержит 226 paths. Копии backend/frontend идентичны по SHA-256
`25771D6D04143679EAF2D63EC12EACE4BE2FF7B597B948389BADAE4F500CBEE4`, а
TypeScript schema генерируется из этой спецификации.
## Operations API

- `GET /api/v1/operations/snapshot` — PII-free read model состояния локального
  узла;
- `GET /api/v1/operations/metrics` — Prometheus text exposition с bounded
  labels.

Оба endpoint требуют `COOPERATIVE_ADMIN`, `SECURITY_ADMIN` или `AUDITOR`.
Анонимный запрос получает `401`, пользователь без роли — `403`. Endpoint metrics
не является публичным `/metrics` и должен оставаться за общей auth/gateway
политикой.

## Реализация federated discovery API Slice 13

Общий OpenAPI содержит 242 paths, из них 64 относятся к
`/api/v1/federation`. Каталог публикует offers, indexes, logistics quotes,
direct/indexed/cached search, live verification, purchase intents, отдельные
goods/logistics reserves, commit/cancel и receipt read model.

`POST /api/v1/federation/peer/messages` принимает только signed envelope
`CC-PEER-1`. Входящий request связывает message, source, target, capability,
operation, fingerprint, payload hash и короткое time window. Ответ подписан
home node и связан с точным request hash. Browser API не принимает внешнюю
подпись резерва от пользователя: backend получает evidence непосредственно от
home node.

Commit и cancel являются recoverable двухфазными командами. После сохранения
`COMMITTING` или `CANCELLING` повтор использует исходный expected version,
собирает отсутствующие remote acknowledgements и только затем завершает intent.
Полный контракт и результаты проверок: [implemented_slice_13.md](implemented_slice_13.md).

## Реализация inter-node clearing API Slice 14

Общий OpenAPI содержит 254 paths. Префикс `/api/v1/federated-clearing`
публикует 12 paths: policies, obligations, cycles, полное evidence и отдельные
команды collect snapshots, prepare, proposal, collect approvals, local
approval, commit, recovery и release. Каждая command использует
`Idempotency-Key`; переходы проверяют текущее состояние, версии и hashes внутри
PostgreSQL-транзакции.

Межузловая доставка использует существующий authenticated endpoint
`POST /api/v1/federation/peer/messages` с отдельными clearing operations и
capabilities. Commit payload содержит полный набор signed prepare receipts и
approvals, поэтому lagging participant может независимо восстановить evidence,
проверить certificate и применить результат без общей БД. Canonical peer
response возвращается без повторной сериализации подписанного документа.

Точный lifecycle и трёхузловое доказательство: [implemented_slice_14.md](implemented_slice_14.md).

## Личная адресная книга

Все маршруты привязаны к `principal.member_id`; произвольный `member_id` клиент не передаёт.

```text
GET  /api/v1/participant/addresses
POST /api/v1/participant/addresses
PUT  /api/v1/participant/addresses/{address_id}
POST /api/v1/participant/addresses/{address_id}/archive
```

Команды требуют `Idempotency-Key`; изменение и архивирование также требуют
`expected_version`. Чужой адрес скрывается как `404`. В audit записываются идентификатор,
назначение, публичный код района и версия, но не точный адрес, телефон или инструкции.
Выбор записи в интерфейсе копирует значения в предложение или заказ, поэтому дальнейшее
изменение адресной книги не меняет уже созданную хозяйственную запись.
## Проверка аномалий Slice 19

Scoped API опубликован под `/api/v1/antifraud`:

```text
GET  /api/v1/antifraud/rules
GET  /api/v1/antifraud/overview
GET  /api/v1/antifraud/scans
GET  /api/v1/antifraud/signals
POST /api/v1/antifraud/scans
POST /api/v1/antifraud/signals/{signal_id}/review
POST /api/v1/antifraud/signals/{signal_id}/decision
```

Чтение разрешено `RISK_ADMIN`, `AUDITOR` и `SECURITY_ADMIN` в пределах их
cooperative scope. Запуск требует `RISK_ADMIN`; рассмотрение и решение требуют
`AUDITOR`. Все команды требуют `Idempotency-Key`, а переход сигнала также
проверяет `expected_version`. Решение принимает только `CLEARED` или
`CONFIRMED`, непустое обоснование и список READY evidence.

Ответ не содержит обвинения или итогового social score. Он возвращает версию
алгоритма и правила, тип и UUID объекта, тяжесть, действие, статус, число
наблюдений, локализуемую причину, наблюдавшиеся факты и пороги.

`GET /rules` публикует манифест алгоритма `2.0.0`: 13 requirement classes, 15
rules, SHA-256, версию синтетического regression-набора, действие каждого
правила и `production_approved=false`. Endpoint имеет ту же read-role policy,
но не требует cooperative parameter, поскольку манифест статичен для версии
приложения и не раскрывает хозяйственные данные. Детали и границы:
[implemented_slice_19.md](implemented_slice_19.md) и
[implemented_slice_21.md](implemented_slice_21.md).

## Административный реестр Slice 22

```text
GET/POST /api/v1/admin/cooperatives
POST     /api/v1/admin/cooperatives/{id}/transitions
GET/POST /api/v1/admin/members
POST     /api/v1/admin/members/{id}/transitions
GET/POST /api/v1/admin/memberships
POST     /api/v1/admin/memberships/{id}/transitions
GET/POST /api/v1/admin/users
POST     /api/v1/admin/users/{id}/transitions
```

List и overview endpoints ограничиваются cooperative scope действующих ролей.
Transition request содержит target status, reason, expected version и
idempotency key. Отключение User немедленно отзывает его active sessions;
self-disable отклоняется. `cooperative_id` при создании Member может быть опущен
только совместимым старым клиентом регистратора с ровно одним доступным scope.
## Безопасный ввод участников Slice 23

`POST /api/v1/admin/members/duplicate-check` возвращает кандидатов по точному хешу identifier и нормализованному имени в разрешённом cooperative scope. `POST /api/v1/admin/members` принимает необязательный `duplicate_resolution_code`; совпадение имени без явного решения отклоняется.

Массовый workflow использует `/api/v1/admin/imports`, `/{batch_id}/rows`, `/{batch_id}/dry-run`, `/{batch_id}/decision` и `/{batch_id}/apply`. Создание, dry run и применение требуют постоянной роли `MEMBER_REGISTRAR`; решение требует постоянной роли `DATA_STEWARD` и другого пользователя. Все команды используют `Idempotency-Key` и `expected_version`. Устаревший отчёт возвращает `MEMBER_IMPORT_PREVIEW_STALE` и не создаёт ни одной строки.

## Объединение дубликатов Slice 25

```text
GET  /api/v1/admin/member-merge-cases
POST /api/v1/admin/member-merge-cases
POST /api/v1/admin/member-merge-cases/{case_id}/decision
```

Request содержит cooperative, source/survivor UUID, версии обеих карточек, 1-10 safe evidence refs и reason. Создание требует permanent `MEMBER_REGISTRAR` или `DATA_STEWARD`. Decision требует другого permanent `SECURITY_ADMIN`, персональный member и TOTP step-up. Все команды идемпотентны.

`BLOCKED` является нормальным terminal result, а не частичным сбоем: blocker summary возвращает category codes и counts ссылок без PII. `APPROVED` означает перенос только identity records и сохранение source как `MERGED`. Cross-cooperative и economic-reference cases возвращают безопасную остановку.

## Выход и преемственность Slice 26

| Method | Path | Назначение |
|---|---|---|
| `GET` | `/api/v1/admin/member-continuity-cases` | scoped список дел и сгруппированных ссылок |
| `POST` | `/api/v1/admin/member-continuity-cases` | создать дело и атомарно остановить доступ |
| `POST` | `/api/v1/admin/member-continuity-cases/{continuity_case_id}/decision` | независимое TOTP-защищённое решение |

Создание разрешено только постоянной персональной роли `MEMBER_REGISTRAR`, `COOPERATIVE_ADMIN` или `SECURITY_ADMIN`. Решение принимает другой постоянный персональный `SECURITY_ADMIN`; временное полномочие и собственное дело отклоняются. Mutating requests используют `Idempotency-Key`, expected version и request id. `409` означает self-review, stale state либо fail-closed блокировку; машинный код преобразуется GUI в понятное RU/EN сообщение.

## Аварийная передача хранения Slice 27

`GET /api/v1/inventory/custody-continuity-cases` возвращает scoped дела и строки пересчета. `GET /custody-continuity-sources` показывает только подтвержденные случаи смерти или недееспособности с активным складским назначением и партиями. `GET /custody-continuity-candidates` требует постоянную административную роль и исключает уже ответственных за склад.

Команды создания, пересчета, защищенного решения и личной приемки описаны в [implemented_slice_27.md](implemented_slice_27.md). Все команды версионированы и идемпотентны; решение `SECURITY_ADMIN` требует step-up. HTTP `201` означает сохраненное подписанное событие, а `BLOCKED` является успешным fail-closed результатом, а не скрытой серверной ошибкой.

## Финальная ограниченная компенсация Slice 30

```text
GET  /api/v1/risk/compensations
POST /api/v1/risk/liability-cases/{case_id}/compensations
POST /api/v1/risk/compensations/{transfer_id}/acceptance
POST /api/v1/risk/compensations/{transfer_id}/void
```

Список ограничен cooperative scope служебной роли либо личным участием
ответственного/получателя. Авторизация требует final trust decision, точные
ссылки liability/trust/account, независимого `RISK_ADMIN`, READY evidence,
`Idempotency-Key` и expected versions. Она только резервирует bounded amount.
Settlement выполняет только владелец целевого member account личной acceptance;
void до acceptance требует другого независимого оператора, причины и evidence.
Сырые machine codes переводятся интерфейсом в понятные RU/EN сообщения.

### Гарантия event_id адресной книги

Команды `POST /api/v1/participant/addresses`,
`PUT /api/v1/participant/addresses/{address_id}` и
`POST /api/v1/participant/addresses/{address_id}/archive` возвращают
`data.event_id` реального `journal.signed_events.event_id`. Это не audit UUID.
Повтор с тем же idempotency key возвращает тот же event UUID и
`replayed=true`.
