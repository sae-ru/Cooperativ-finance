# Модель угроз

Статус: исходная threat model; обновляется на каждом значимом slice.

## Активы

1. Физические товары и доказательства их существования.
2. Товарные права, обязательства, паи и лимиты.
3. Подписанный журнал и clearing proofs.
4. Закрытые ключи и recovery material.
5. Персональные, медицинские и whistleblower данные.
6. Политики кризиса, санкций и распределения помощи.
7. Работоспособность локального узла и backups.

## Потенциальные нарушители

- внешний атакующий без учётной записи;
- обычный участник, превышающий полномочия;
- оператор или администратор;
- сговор двух обязательных ролей;
- контролёр, аудитор или арбитр с конфликтом интересов;
- захвативший устройство или съёмный носитель;
- скомпрометированный соседний узел;
- поставщик вредоносного обновления;
- лицо, оказывающее физическое давление на подписанта.

## Доверительные границы

Browser/API, API/PostgreSQL, API/blob store, worker/outbox, node/package,
operator/key store, backup/media, system/paper process.

## Ключевые attack paths

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| выпуск сверх остатка | row lock, CHECK, reservation, unique, property test | сговор о ложном физическом остатке |
| двойное погашение | conditional transition, unique redemption, idempotency | компрометация нескольких ролей |
| подмена партии | custody chain, dual attestation, evidence hash | физическая фальсификация доказательств |
| переписывание журнала | append-only DB role, hash chain, external roots/backups | полный захват узла до публикации root |
| replay package | inbox unique, nonce, sequence, expiry | stolen active node key |
| кража ключа | encrypted storage, step-up, rotation, limits | coercion владельца активного ключа |
| admin escalation | separation of duties, signed recovery/break-glass events, source/scope/expiry | сговор двух контрольных сотрудников |
| кража пароля критической роли | Argon2id, TOTP, server-side step-up, revoke | кража пароля и активного устройства одновременно |
| replay TOTP | moving-counter replay guard, ±30 секунд, brute-force lock | захват активной server-side сессии внутри step-up TTL |
| единоличное восстановление себе | запрет requester/target/decider, персональная постоянная роль, signed event | сговор независимого approver |
| превращение break-glass в постоянную роль | отдельный source/lifecycle, обычные role endpoints отклоняют, max 60 минут | ошибочно слишком широкий allowlist/scope |
| подмена подтверждённых условий | versioned canonical hash, подпись каждой стороны, optimistic lock | принуждение стороны подтвердить ложные условия |
| завышение исполнения | submitted reserve, независимая приёмка кредитором, quantity CHECK | сговор должника и кредитора |
| подмена перевозчика | named carrier member/user, role scope, evidence на pickup/delivery | передача физического доступа без фиксации |
| конфликт интересов решающего спор | запрет opener/debtor/creditor, role check, signed resolution | скрытая аффилированность |
| арбитр рассматривает собственное решение | actor separation, обязательная conflict declaration, panel snapshot | скрытая связь вне реестра |
| обход временной меры через соседний API | shared enforcement в identity/risk, typed blocked actions, integration tests | новый модуль не подключил enforcement |
| удаление отмененного решения или факта | append-only trigger, correction event, journal chain | DB superuser может нарушить локальное хранение |
| круговое поручительство | guarantee graph, cycle/depth check, aggregate exposure | скрытые отношения вне известных данных |
| повтор поступления или выплаты из общего резерва | отдельное доказательство, проверка номера и содержимого, независимое решение, ключ назначения и блокировка кооператива | подложный документ с изменённым номером, сговор подписантов |
| увеличение доступного остатка за счёт прогноза, подмена цели взноса или повторное использование лимита в следующей волне | раздельный учёт денег и цели, перепроверка под блокировкой, накопительные лимиты, [модель серии](adaptive_reserve.md) без команд и хеша распределения | неверная оценка темпа взносов и личных запасов, скрытые связи и более тяжёлые кризисы |
| повторная выдача по старому долгу, смешение прогноза с реальной блокировкой, раскрытие просрочек | уникальный источник, остаток покрытия, отдельная [проба](prolonged_distress.md) без команд, закрытый доступ и запрет кэширования | ошибочные исходные остатки, неверное толкование модельной просрочки как виновности |
| сокрытие просрочки переносом срока, повторное согласование, фиктивное исполнение, дробление новых заказов | [согласие сторон](debt_workout.md) на хеш, блокировка и версия, исходная дата и полная валовая позиция, проверка всех просроченных долгов при каждой сделке | сговор, недостоверные акты и концентрация заказов на выбранном поставщике |
| повторный учёт партий, подмена условий, фиктивная свободная мощность или скрытая потеря выручки поставщика | [Сверка подписанных условий и резервов](demand_optimization.md), общий предел выпуска, контроль календаря каждого плательщика, порог потерь каждого получателя и повторная проверка лимитов корзины. Доступ закрытый, без кэша. Фактический выпуск и обязательства за пределами снимка требуют независимой проверки |
| повторное использование чужой партии или времени станка, недооценка затрат и пропуск позднего неплатежа | [Проверка остатков после выдачи прав, сроков и загрузки всей корзины](production_planning.md), учёт предоплаты и ежедневного исполнения на 84 дня. Ручные оценки не подтверждают право распоряжения. Разные ручные обозначения одного физического ресурса или конкурентные расчёты требуют проверки перед исполнением |
| повторный расход аванса, фиктивное пополнение или перенос просрочки на покупателя и кредитора | [Сверка запасов, поступлений и выплат трёх периодов](production_cycle.md). Участники и лимиты проверяются на снимке. Условия повторения и остатки средств подтверждаются отдельно. Планы и средства не рассылаются и не изменяют учёт |
| фиктивный внутренний доход, круговая предоплата или повторный учёт утраченного сырья | [Проверка звеньев, источника оплаты труда, возвратов и физической недостачи](internal_supply.md). Участники проверяются на снимке. Возврат денег не восстанавливает запас. Введённые вручную цены и возможности поставщиков требуют подтверждения |
| повторное использование удержания, фиктивный взнос, двойное возмещение или запуск без сырья | [Контроль траншей и восстановления](staged_recovery.md). Роли разделены, взнос блокируется на период, требования уменьшаются после покрытия, сырьё поступает только при оплаченной закупке. Попытка, задерживающая старые платежи, отклоняется. Согласие и фактическую приёмку проверяют отдельно |
| двойное расходование резерва, фиктивная мощность замены, использование сведений о будущей аварии | [Резерв восстановления и запасные цепочки](production_continuity.md). Лимиты, независимость участников, свободные деньги и прежние выплаты проверяются до расходования. Звено не дублируется в выбранном варианте. Срыв моделируется после выбора оплаченной закупки. Фактическую мощность и наличие средств подтверждают отдельно |
| повторное использование взноса или бюджета в новом месяце, ложная диверсификация, игнорирование отдалённого платежа | [Длинный календарь](production_resilience.md). Взносы и бюджеты имеют накопительные пределы. Проверяются все сроки до конца горизонта. Объём учитывается на каждом звене. При аварии у общего звена блокируются все связанные варианты. Будущие платежи и заявленную независимость поставщиков нужно подтверждать на узле |
| расход по пробному или устаревшему дефолту | симуляция без хеша распределения, повторный расчёт текущих задержек, проверка группы и доступного баланса | изменение фактического остатка или платежей за пределами узла |
| перерасход пая конкурентными acceptance | cooperative advisory lock, повторный preview, account/group limits | захват БД superuser |
| взыскание защищённого пая | отдельный protected amount, coverage cap, assessment без execution | неверно утверждённая policy |
| самоутверждение policy или связанности | active membership, dual control, запрет инициатора/сторон | скрытая аффилированность проверяющего |
| оценка ущерба выше max loss | aggregate DB/domain check, optimistic version, signed assessment | сговор при установке исходного max loss |
| подмена frozen input клиринга | immutable snapshot, obligation versions, input hash | захват DB superuser до внешней фиксации root |
| недетерминированный или подменённый результат | versioned pure engine, canonical hashes, proof verifier, golden/permutation tests | ошибка утверждённого алгоритма |
| двойная финализация цикла | row/advisory locks, optimistic version, idempotency, unique proof | отказ узла внутри недоступной транзакции |
| клиринг спорного обязательства | dispute window, evidence, final recheck, independent resolver | скрытое давление на участника не открыть спор |
| сговор operator/controller/finalizer | раздельные active roles, actor refs, signed journal, audit | реальный сговор трёх лиц |
| покупка репутации | donation excluded from formula | социальное давление вне системы |
| присвоение помощи | dual approval, delivery proof, recipient complaint | давление на получателя/свидетеля |
| ложная нуждаемость | minimal evidence, independent review, appeal | невозможность полной проверки в кризис |
| вредоносное обновление | release signature, SBOM, offline verify, rollback | компрометация release keys/build chain |
| ransomware | least privilege, offline immutable backup, restore drill | одновременная потеря ключей и backups |
| утечка PII | data separation, scopes, encrypted blobs, audit | screenshots и физический доступ |
| DoS локального узла | limits, local network, degraded runbook, paper forms | потеря энергии/оборудования |

## Abuse cases, обязательные для тестов

- один человек создаёт обе обязательные подписи через разные аккаунты;
- отозванная роль подтверждает pending approval;
- инициатор или получатель recovery пытается одобрить собственный запрос;
- один TOTP-код повторно используется для двух step-up;
- серия неверных TOTP не приводит к локальной блокировке;
- пользователь с одним только break-glass пытается восстановить доступ или выдать новое аварийное право;
- временная роль остаётся доступной в уже открытой сессии после revoke/expiry;
- обычный endpoint назначения роли пытается активировать break-glass authority anchor;
- оператор меняет terms после первой подписи;
- повторный Idempotency-Key используется с другим payload;
- сторона подтверждает прежний hash после пересмотра условий;
- должник предъявляет больше остатка или два исполнения одновременно;
- другой логистический пользователь пытается продолжить принятый заказ;
- заявитель, должник или кредитор пытается разрешить собственный спор;
- два workers одновременно применяют одну outbox запись;
- приложение пытается commit signed event без signature или outbox;
- worker падает после consumer receipt, но до изменения outbox status;
- два клиента резервируют последний остаток;
- импорт содержит валидную подпись и несовместимую policy version;
- package пропускает часть node sequence;
- backup manifest валиден, но blob отсутствует;
- администратор пытается удалить signed event;
- донор получает повышенный score или приоритет помощи;
- арбитр рассматривает собственное первоначальное решение;
- сторона дела или арбитр с конфликтом пытается вынести решение;
- исходный арбитр пытается решить апелляцию;
- отмененное решение пытаются обновить или удалить вместо correction;
- активный запрет новой гарантии обходят через bounded-risk API;
- глобальный аудитор не входит в cooperative member list, но UI подменяет выбранный профиль;
- protected share reserve попадает во взыскание;
- два одновременных acceptance резервируют один и тот же остаток;
- владелец подтверждает старый terms hash после изменения commitment;
- одна liability assessment или их сумма превышает max loss;
- инициатор policy, сторона related link или владелец пая принимает собственное контрольное решение;
- operator меняет obligation после freeze и пытается финализировать старый preview;
- controller подтверждает другой input/result hash или собственный preview;
- участник открывает спор без READY evidence либо решает собственный спор;
- два finalizer одновременно применяют один clearing result;
- proof содержит валидный внешний hash, но подменённый input, parameters или result;
- отрицательный quantity_cleared или сумма fulfilled/cleared превышает total;
- PWA показывает локальный draft как подтверждённую операцию.

## Физические угрозы

Software не подтверждает физический факт самостоятельно. Для критического
товара нужны независимые роли, выборочные сверки, меры/весы, custody transfer,
фото или акт, неожиданный аудит и процедура расхождения.

## Риски, которые нельзя устранить кодом

- юридическая неисполнимость договоров;
- недостоверная исходная оценка товара;
- массовый сговор сообщества;
- физическое насилие и захват склада;
- длительная потеря энергии и оборудования;
- дискриминационная политика, утверждённая организацией;
- отсутствие реальных резервов.

Для них требуются governance, аудит, внешние наблюдатели, бумажный контур и
условия остановки пилота.

## Delta Slice 9: солидарная помощь

| Угроза | Реализованный контроль | Остаточный риск |
|---|---|---|
| обещание показано как доступный актив | pledge хранится отдельно и исключён из balance query | оператор может неверно объяснить смысл вне системы |
| двойное распределение последнего остатка | cooperative advisory lock, повторный bucket balance, concurrency test | DB-superuser или физически ложный приход |
| оператор утверждает собственное решение | разные actor ids, controller role, conflict exclusions, signed approval | скрытая связь между людьми |
| фиктивный вклад или выдача | READY content-addressed evidence, независимая проверка, recipient/witness attestation | сговор и постановочное доказательство |
| утечка личности получателя | private condition, минимальные DTO, обезличенный immutable report | screenshot или физический доступ оператора |
| покупка репутации вкладом | отсутствие записей в reputation/risk/obligation и cross-module integration test | социальное давление вне системы |
| потеря жалобы | OPEN complaint приостанавливает невыданный allocation; решение append-only | давление не подавать жалобу |
| destructive rollback скрывает выдачи | downgrade guard по данным/ролям, append-only records, journal hash-chain | захват DB-superuser и резервных копий |

Обязательные abuse tests: два concurrent approval сверх остатка; donor/verifier совпадают; proposer пытается сам утвердить allocation; чужой участник читает заявку; pledge увеличивает balance; donation создаёт debt или reputation benefit; runtime-role обновляет delivery/report.
## Delta Slice 10: резервы и кризис

| Угроза | Реализованный контроль | Остаточный риск |
|---|---|---|
| ложный запас повышает статус резерва | только physical verified snapshot с READY evidence, independent role и append-only history | сговор контролёра и физическая подделка акта |
| бессрочная чрезвычайная власть | review/expiry/maximum end, предел 90 дней, capability check по текущему времени | давление на независимого reviewer |
| operator активирует собственный режим | разные person ids для proposal/activation, scoped roles, signed events | сговор двух людей |
| stale snapshot подтверждает лишнюю выдачу | frozen snapshot hash, age bound, повторная проверка при confirm | ложный свежий physical count |
| два плана резервируют один остаток | cooperative advisory lock и повторный aggregate reserve; concurrency test | DB-superuser |
| protected minimum игнорируется weighted формулой | отдельный базовый слой, shortage делится поровну, unit tests | дискриминационная eligibility policy вне алгоритма |
| скрытая смена нормативов/правила | versioned terms hash и signed atomic retirement прежней policy | governance утвердил вредное правило |
| policy заменяется с открытыми выдачами | rotation блокируется active mandate или PROPOSED/RESERVED allocations | ошибочная ручная сверка после физической выдачи |
| approving person выдаёт ration себе | запрет recipient/confirmer/issuer overlap и evidence | подставной получатель |
| подделка или replay бумажной формы | cooperative serial unique, checksum, expiry, independent record, payload hash | украденный оригинал до регистрации |
| истёкший mandate продолжает действовать | capability enforcement вычисляет effective expiry без ожидания worker | неверные часы узла |
| rollback скрывает режим или выдачи | populated downgrade guard, append-only records, journal chain | захват DB-superuser и backups |

Обязательные abuse tests: concurrent confirm одного verified stock; rejected stock
увеличивает reserve; committed превышает verified; proposer активирует свой
mandate/rule; confirm использует stale snapshot/hash; выдачу выполняет получатель;
paper form вводится повторно или после expiry; rule заменяется с открытым
allocation; истёкший mandate пытается выполнить capability; runtime-role изменяет
snapshot/review/issuance/report.

## Дополнение Slice 11: federation и recovery

| Угроза | Контроль |
|---|---|
| подмена узла | passport key, technical challenge, independent audit |
| захват одним человеком | пять named assignments и несовместимые роли |
| replay пакета | package id, source checkpoint, inbox uniqueness, idempotent apply |
| zip/path bomb | bounded deterministic package parser и manifest allowlist |
| fork/rollback истории | previous checkpoint, signed receipts и conflict state |
| превышение внешнего риска | active contract, bilateral limit, bond и exposure lock |
| скомпрометированный ключ | incident, quarantine, revoke timeline, dual-proof rotation |
| фиктивный бумажный ввод | serial/QR/checksum, signatures, evidence и independent recorder |
| повреждённый backup | SHA-256, archive parse, signed journal и isolated restore drill |
| вредоносный offline release | independently provisioned public key, signature/checksums, OCI digest |

Оставшийся высокий организационный риск: один оператор может владеть host,
backup media и recovery material вне контроля приложения. Production требует
разделения хранителей, FULL restore drill и независимого security review.

## Дополнение Slice 13: онлайн-поиск и резервы

| Угроза | Реализованный контроль | Остаточный риск |
|---|---|---|
| подмена offer/quote или home node | canonical signature, certificate fingerprint, target/source binding, sequence и expiry | компрометация действующего ключа до quarantine |
| replay межузловой команды | message uniqueness, request hash и возврат прежнего signed response | потеря доступности при переполнении до gateway limit |
| SSRF через endpoint узла | endpoint берётся только из audited node record, protocol/capability gate, bounded transport | ошибочно утверждённый внутренний endpoint |
| oversell товара или capacity | row/advisory locks, повторный aggregate active hold, concurrency tests | DB-superuser или ложный исходный остаток |
| browser подсовывает подпись удалённого узла | external signature отсутствует в public reserve DTO; backend сам вызывает home node | захват buyer backend |
| превышение риска peer | exact bilateral limit, package/unsettled checks и locked NodeExposure | governance установил чрезмерный лимит |
| зависшая частичная saga | durable COMMITTING/CANCELLING, idempotent remote ack, retry с исходной version, expiry worker | длительная недоступность peer требует операционного решения |
| освобождение уже committed ресурса | home node запрещает release после commit | компенсация после commit требует отдельного хозяйственного процесса |
| HTTP interception | production-like mode требует HTTPS, доступен CA/client certificate, signature остаётся обязательной | неверная PKI/host-конфигурация |
| утечка каталога | capability/data-scope contract, bounded query и publish precision | разрешённый peer агрегирует легально полученные данные |

Обязательные abuse tests: altered replay; wrong source/target/capability;
expired envelope; неверная response signature; oversell локальным и удалённым
hold; reserve без bilateral limit; превышение package/exposure; клиентская
external signature; partial commit/cancel recovery; expiry и release exposure.

## Дополнение Slice 14: межузловой клиринг

| Угроза | Реализованный контроль | Остаточный риск |
|---|---|---|
| coordinator меняет snapshot или proposal | canonical hashes, подписи участников и независимое воспроизведение result | сговор всех affected controllers |
| commit без согласия affected node | certificate требует полный required-node набор approvals | ошибочно утверждённый состав affected nodes |
| превышение bilateral exposure | prepare под DB lock и точные Decimal limits | governance установил чрезмерный лимит |
| response меняется после подписи | возврат exact canonical signed document и byte-level test | компрометация runtime до подписи |
| lagging node применяет неполный certificate | полный пакет prepare receipts/approvals и независимая проверка каждой подписи | длительная потеря узла после финальности |
| повторная доставка списывает остаток дважды | unique certificate apply, idempotency и transaction locks | захват DB-superuser |
| timeout отменяет уже committed результат | release разрешён только до certificate; после него recovery обязателен | ошибочная ручная процедура вне приложения |
| один человек собирает и финализирует цикл | раздельные operator/controller/finalizer capabilities и actor evidence | скрытый сговор или общие учётные данные |

Обязательные abuse tests: altered canonical response, чужой signer, missing или
extra required hashes, expired prepare, changed obligation version, insufficient
limit, duplicate apply, conflicting certificate и release после finality.
## Дополнение Slice 19: проверка аномалий

| Угроза | Реализованный контроль | Остаточный риск |
|---|---|---|
| алгоритм автоматически обвиняет участника | только `WARN`/`HOLD`, `automatic_decisions=0`, решение человеком с evidence | внешнее давление считать сигнал доказанной виной |
| детектор снимает собственное удержание | разные member ids, DB CHECK, role/scope check и signed actors | скрытая связь между разными людьми |
| оператор меняет причину после обнаружения | immutable facts/thresholds/rule/subject trigger и journal event | DB superuser и захват signing key |
| ложное снятие удержания | только назначенный reviewer, READY evidence, rationale и optimistic version | сговор аудитора с участником |
| обход удержания через другой endpoint | общий enforcement для offer, quote, purchase intent и share exposure | новый хозяйственный endpoint не подключил enforcement |
| повторный запуск заваливает очередь дублями | partial unique active signal и recurrence counter | разные правила описывают один реальный эпизод |
| ложное срабатывание медианного правила | минимум три сопоставимых записи и показ факта/порога | малый или скоординированно искажённый рынок |
| глобальная node role создаёт запись вне cooperative scope | обязательный persisted `cooperative_id`, fail-closed выбор членства и owner-scoped checks каждого связанного объекта | ошибочное администрирование членств |
| signal API раскрывает чужой кооператив | cooperative role scope и scoped predicates | неверно назначенная глобальная роль |
| антифрод превращается в скрытый social score | нет агрегированного персонального балла, reputation event или автоматической санкции | ручное внесистемное ранжирование |

Обязательные abuse tests: изменение immutable основания прямым SQL; детектор с
ролью аудитора начинает собственное рассмотрение; пользователь повторяет
заблокированную команду через соседний API; решение без READY evidence; stale
`expected_version`; повторный scan одного active signal; роль из другого
кооператива читает очередь.

## Дополнение Slice 21: связанные участники и межконтурный сговор

| Угроза | Реализованный контроль | Остаточный риск |
|---|---|---|
| взаимная накрутка связанных аккаунтов | active related link и положительные события в обоих направлениях | незафиксированная связь или посредники вне компоненты |
| дробление ниже лимита | достижимый near-limit WARN по серии однотипных малых обязательств | законная сезонная серия даёт false positive |
| концентрация критического ресурса | active reserve target, verified/frozen positive stock и транзитивная related component | ложный физический остаток или скрытый бенефициар |
| синхронные оценки | один context, 10-minute window, минимум два автора | медленная координация вне окна |
| доверие покупается помощью | verifier взноса совпадает с автором последующей положительной оценки | вознаграждение через третье лицо или позднее 72 часов |
| оператор решает в пользу связанного лица | direct related link для allocation/approval/arbitration и `HOLD` | незадекларированная связь |
| кампании дробятся ради обхода контроля | три пересекающиеся кампании одного creator/fund | координация нескольких формально разных creators |
| санкция обходится новым аккаунтом | active sanction, active related link и member создан после начала санкции | новая личность не связана в identity index |
| каталог создаёт ложное чувство точности | version/hash/dataset в scan, synthetic scope и `production_approved=false` | оператор игнорирует предупреждение и использует rule как обвинение |

Правила теперь покрывают все классы раздела 24.5, но организованный сговор нельзя
считать полностью выявленным. Нужны пилотный размеченный набор, измерение ложных
срабатываний, drift/adversarial/privacy review и обязательное декларирование
связей. Необъяснимая итоговая «карма риска» и автоматическая санкция по сигналу
по-прежнему запрещены.

## Дополнение Slice 24: внешние программные интеграции

| Угроза | Реализованный контроль | Остаточный риск |
|---|---|---|
| внешнюю программу заводят как человека с широкими ролями | отдельные `ServiceClient`, credential и token tables; machine token не проходит human dependencies | администратор вручную создаст лишний human account вне процедуры |
| один человек незаметно подключает свою программу | permanent manager request, отдельный permanent security reviewer, personal member и TOTP step-up | сговор двух сотрудников или общая TOTP-учётная запись |
| break-glass превращается в постоянный machine access | `RoleGrantSource.ASSIGNMENT` обязателен для request/decision/protective actor | неверно выданная постоянная роль |
| secret утекает из БД, журнала или idempotency replay | хранится только hash/prefix, secret возвращается один раз и отсутствует в replay/audit/journal | screenshot, clipboard, лог внешней программы или плохое secret storage |
| похищенный token используется из другой сети | token server-side revocable, source-IP bound, credential/client/owner recheck на каждом запросе | атакующий находится в разрешённой сети |
| подделка `X-Forwarded-For` обходит allowlist | API доступен только через штатный gateway; forwarded IP считается доверенным только от изолированного proxy | ошибочная публикация API-порта или дополнительный недоверенный proxy |
| allowlist случайно открывает весь Интернет | CIDR normalization и запрет IPv4/IPv6 `/0`; GUI требует явно заполнить пустой allowlist | слишком широкий, но не `/0`, утверждённый диапазон |
| интеграция получает скрытые новые возможности | точный allowlist из двух scopes и `require_scope` на каждом runtime endpoint | будущий endpoint забудет scope enforcement |
| каталог используется как SSRF/direct peer scanner | service API запрещает `DIRECT`, сохраняет bounded search и действующие federation policies | разрешённая indexed выдача агрегируется внешней программой |
| бухгалтерская выгрузка чужого кооператива | token owner cooperative сравнивается с clearing cycle owner | чрезмерная глобальная human role читает admin metadata |
| credential rotation оставляет старые sessions | active credential retires, все tokens client отзываются в одной transaction | внешняя программа продолжает хранить старый secret и создаёт шум входа |
| защитный отзыв ломает работу людей | service transitions не изменяют `User`, role или human session | интеграция была единственным практическим способом выполнить процесс |
| rate-limit таблицы или token history растут без границ | PostgreSQL minute buckets, worker retention 2/30 days и cleanup integration test | worker outage временно увеличивает объём таблиц |
| PII технического контакта утекает в signed federation journal | contact остаётся в owner-scoped identity table и исключён из signed payload | authorised auditor или backup custodian видит contact data |

Обязательные deployment checks: API container не публикует host port; только
gateway находится в edge network; proxy очищает входные forwarded headers;
allowlist соответствует реальному egress внешней программы; secret сохраняется в
отдельном secret store; compromised-secret drill доказывает rotation/revoke и
непрерывность human login. Эти проверки требуют независимого security review и
не закрываются component/integration tests.
## Дополнение Slice 25: объединение дубликатов участников

| Угроза | Реализованный контроль | Остаточный риск |
|---|---|---|
| оператор удаляет неудобную карточку и её историю | source не удаляется, status `MERGED` требует survivor self-FK, mapping входит в signed event | ошибочно выбран правильный survivor |
| один сотрудник объединяет себя или связанное лицо | permanent registrar/data steward request, другой permanent security reviewer, personal actor и TOTP | сговор двух сотрудников или общая TOTP-учётная запись |
| break-glass используется для сокрытия identity | request/review принимают только `RoleGrantSource.ASSIGNMENT` | неправомерно выданная постоянная роль |
| merge переписывает автора старого события | journal и все другие non-identity FK являются blocker; исторические refs не обновляются | юридический оператор вручную создаст компенсирующие события неверно |
| новый модуль забыли добавить в blocker registry | PostgreSQL function динамически перечисляет фактические FK на `identity.members` | ссылка без FK или внешний blob/search index не обнаружены |
| две учётные записи дают захват доступа | обе user links дают `IDENTITY_ACCOUNT_CONFLICT`; переносится только единственный source user при пустом survivor | администратор заранее ошибочно отключит нужный login |
| unique collision ломает merge частично | membership/address/account conflicts проверяются до update и повторно под row locks; одна transaction | будущая identity unique constraint не добавлена в preflight, но transaction rollback сохранит данные |
| карточка изменилась после создания дела | versions source/survivor записаны в case и повторно проверяются при решении | изменение во внешнем хранилище без version/FK |
| старое pending дело навсегда блокирует source | expiry показывается в read model, при новой заявке старое дело закрывается signed expiration event | без новой заявки физический status остаётся pending до review/cleanup |
| blocker summary раскрывает PII или схему БД | signed/API payload содержит только codes/counts; GUI группирует schema по предметным областям и не показывает table/column | администратор с прямым DB-доступом видит metadata |
| cross-cooperative merge обходит юридический контур | обе карточки обязаны иметь тот же `registered_by_cooperative_id`; иначе fail-closed | ошибочная исходная cooperative attribution требует отдельной correction procedure |
| цепочка merge скрывает происхождение | survivor со status `MERGED` запрещён; source с inbound merge self-FK обнаруживается как blocker | будущая утверждённая consolidation цепочка потребует отдельной модели aliases |

Перед production независимый review должен проверить полный FK coverage, таблицы без FK, backup/restore merge history, operator selection UX и процедуру компенсации ошибочного решения. Автоматический перенос паёв, долгов, поручительств, sanctions и reputation запрещён до отдельных доменных workflows.

## Дополнение Slice 26: выход и преемственность

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| Один администратор выводит участника из системы | постоянный персональный requester, независимый `SECURITY_ADMIN`, TOTP и self-review block | сговор двух операторов требует внешнего надзора |
| Участник действует после сообщения | логины отключаются, все sessions отзываются, membership приостанавливается атомарно | внешние незавершённые операции требуют reconciliation |
| Ошибочное сообщение уничтожает доступ | точный versioned snapshot и reject restore без старых sessions | пользователь должен безопасно войти заново |
| Гонка возвращает устаревшее состояние | row locks, version/status blockers, lifecycle `BLOCKED` | ручная проверка может быть длительной |
| Универсальный перенос присваивает паи/долги | экономические FK только группируются и никогда не перенаправляются общей командой | legal succession procedures ещё не реализованы |
| Evidence раскрывает персональные данные | bounded reference/hash, запрет document body в событии и GUI warning | оператор может нарушить регламент ввода |
| Downgrade теряет защитное состояние | migration fail-closed при cases/new statuses | аварийный rollback требует ручного утверждённого плана |

## Дополнение Slice 27: аварийная физическая сохранность

Угрозы: самоназначение администратора, фиктивная инвентаризация, подмена партии между пересчетом и приемкой, автоматическая корректировка недостачи, приемка чужой учетной записью и использование break-glass как постоянной роли. Контроли: разделение четырех персональных субъектов, постоянные роли, TOTP, per-lot hold, optimistic snapshots, content-addressed evidence, повторная блокировка строк перед решением, атомарная смена назначений и подписанный журнал. Остаточный юридический риск собственности и наследования не маскируется технической передачей хранения.

## Дополнение Slice 28: production deployment

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| wrapper называется production, но приложение работает как dev | canonical resolver и persisted `.env`; alias отклоняется | оператор запускает контейнеры вне поставляемых scripts |
| demo data/пароли попадают в реальную эксплуатацию | config, known credentials и DB marker блокируют promotion | прямое злонамеренное изменение БД/volumes вне модели доверия |
| локально изменённый source собирается при установке | обязательный signed bundle и `--no-build --pull never` | verifier/public key скомпрометированы вместе |
| подписан bundle с неутверждённой license policy | обязательный independently pinned policy SHA-256 | неверный hash утверждён организационно |
| параметры проверенной поставки теряются после закрытия shell | bundle/key paths и policy hash сохраняются в `.env`; backup/update читают их без исполнения файла | путь bundle стал недоступен или storage повреждён |
| production update включает faultpoint или DATA_ONLY backup | canonical production guard в обеих ОС | оператор обходит scripts и вручную меняет Compose state |
| evidence скрывает dirty source | clean worktree обязателен, override запрещён | committed malicious change требует review/CI/signature controls |
| режим меняют только переменной Compose | PostgreSQL profile блокирует demo marker и hardened transition | физический DB administrator может подменить state; это должно попасть в external audit |

## Локальная готовность и диагностика Slice 29

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| Подмена host marker даёт ложный зелёный статус | versioned bounded JSON, freshness, enum/range validation, read-only mount в API | пользователь с доступом к host root может подменить marker; production требует OS ACL и независимый осмотр |
| Повторно использованный PID приводит к остановке чужого процесса | stop сверяет PID, случайный `monitor_id` и свежий probe того же monitor; при сомнении fail-closed | полный компромисс учётной записи host позволяет подменить оба файла и process state |
| Probe перестал работать, но старые данные выглядят текущими | stale после 180 секунд, UNKNOWN/WARNING в hardened-среде | оператор игнорирует предупреждение или вручную меняет порог |
| Неисправность ИБП скрыта отсутствием интеграции | `NOT_CONFIGURED` и `UNKNOWN` не считаются OK в staging/pilot/production | ложный override environment вне контроля приложения |
| Диагностический пакет раскрывает PII или секрет | закрытый inventory из четырёх агрегированных файлов; raw logs/PII/secrets/tokens/keys/signed payload исключены | новая метрика может косвенно стать идентифицирующей без privacy review |
| Passphrase попадает в URL, audit или process list | POST body как `SecretStr`; CLI читает отдельный файл; audit содержит только размер и hash ciphertext | TLS termination, браузер или скомпрометированный host видит passphrase в памяти |
| Подмена или подбор пароля к `.ccdiag` | AES-256-GCM, scrypt N=32768/r=8/p=1, случайные salt/nonce, authenticated header | слабая 16-символьная passphrase может иметь низкую энтропию; требуется operator policy |
| Враждебный диагностический архив вызывает zip-slip или exhaustion | AEAD до разбора, общий/entry size limits, точные имена без путей, запрет duplicate, manifest SHA-256 | уязвимость стандартной крипто/ZIP библиотеки или локальный disk-full при записи |
| Экспорт не связан с человеком | обязательный append-only `DIAGNOSTIC_BUNDLE_EXPORTED` с actor, request ID, bytes и SHA-256 | авторизованный оператор может передать уже расшифрованные данные вне системы |

Независимый security/privacy review должен отдельно проверить отсутствие новых
идентифицирующих labels, параметры KDF для целевого оборудования, ACL каталога
`.operations`, реальную NUT/time-sync интеграцию и процедуру передачи passphrase.

## Финальная компенсация Slice 30

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| Жалоба или assessment сразу списывает паи | никакого auto execution; только final decision, отдельная authorization и acceptance | кооператив может утвердить процедурно несправедливый регламент |
| Первоначальный или апелляционный арбитр сам авторизует перенос | запрет всех decision makers по делу, сторон и assessor; отдельный controller | сговор независимых учётных записей требует внешнего надзора |
| Компенсация затрагивает protected amount | service bounds, row locks и DB constraints по доступному `GUARANTEE` остатку | неверный protected amount, ранее утверждённый governance-процессом |
| Гонка создаёт двойной дебет | optimistic version, row locks, active-case unique index и idempotency registry | привилегированный прямой доступ к БД вне приложения |
| Чужой пользователь принимает компенсацию | actor.member_id обязан совпасть с владельцем целевого `PRIMARY` счёта | захваченная персональная сессия до её отзыва |
| Аннулирование скрывает уже принятое возмещение | void только до acceptance, независимый оператор, причина/evidence, append-only event | недобросовестная договорённость операторов до принятия |
| Rollback схемы стирает историю | downgrade `0035 -> 0034` fail-closed при наличии compensation history | аварийное восстановление требует утверждённого ручного плана |
| Технический transfer объявляется юридическим взысканием | UI/docs явно ограничивают baseline и запрещают auto-claim | правовая действительность зависит от юрисдикции и устава кооператива |

## Точная десятичная граница Slice 31

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| браузер округляет большой паевой остаток | API decimal string разбирается в `BigInt` coefficient/scale | сторонний экран может обойти общий helper |
| сумма `0.1 + 0.2` меняет видимый итог | все бизнес-суммы складываются и вычитаются decimal helper | ошибка в новом алгоритме требует независимого review |
| сортировка выбирает неверный предел компенсации | сравнение и минимум выполняются на выровненных целых коэффициентах | сервер остаётся окончательным enforcement boundary |
| локаль меняет само значение | разделители применяются после точного расчёта только при отображении | ручной ввод с неоднозначными разделителями регулируется отдельной validation policy |
| разработчик возвращает `Number` для хозяйственного поля | static source contract и repository scan | новое имя поля нужно добавить в guarded vocabulary |
| старый cache не содержит нового decimal-поля | ограниченный fallback `executed_amount ?? "0"` | несовместимое изменение другого обязательного поля должно fail-closed |

## Прослеживаемость исполнения Slice 32

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| должник указывает чужую или другую партию | сверка cooperative, product, unit, owner и debtor под row lock | ложные исходные складские данные требуют физической проверки |
| одно погашение подтверждает две поставки | service rejection и unique constraint по `redemption_id` | привилегированный прямой доступ к БД вне приложения |
| право погашено после заявленного исполнения | обязательное `completed_at <= performed_at` | неверные часы узла контролируются отдельным readiness gate |
| reconciliation переписывает историю | исходное исполнение не меняется; новая связь, rationale, evidence и signed event | сговор оператора и автора ложного evidence |
| посторонний видит адреса и участников поставки | private participant/carrier/admin scope | авторизованный участник может раскрыть увиденное вне системы |
| rollback удаляет provenance | downgrade `0036` fail-closed при наличии строк | аварийное восстановление требует утверждённого ручного плана |
## Exactly-once Slice 33

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| два оператора выпускают права на один остаток | lot/balance row locks, expected version и exact allocation constraint | прямое изменение БД привилегированным DBA |
| две сессии погашают одно право | redemption/right/lot locks, terminal status и unique movement event | повреждённый restore из несогласованных компонентов |
| параллельные резервы превышают доступное | сериализация общего account/bucket/snapshot и повторный расчёт внутри lock | новая команда может не использовать общий locking contract |
| повтор settlement дважды двигает паи | transfer lock, version, active-case uniqueness и атомарный debit/credit | компромисс runtime DB-role вместе с приложением |
| сетевой retry создаёт второй результат | scoped idempotency registry с payload hash | клиент теряет ключ и намеренно создаёт новую команду; доменные locks всё равно ограничивают итог |
| событие есть без хозяйственного результата или наоборот | event, state, audit и command record в одной DB transaction | внешнее evidence/blob storage требует отдельной reconciliation |

## Подписанная ответственность Slice 34

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| application service забывает ответственность | fail-closed registry и AST coverage всех call sites | неверная классификация нового события требует review registry |
| роль подменена в payload | journal заново читает active assignment/user и сравнивает member/cooperative scope | привилегированный DBA и runtime key скомпрометированы вместе |
| человек действует от имени чужого кооператива | typed `on_behalf_of` обязан совпасть с actor organization | неверно выданная global role требует governance review |
| evidence заменено после команды | полный список и SHA-256 digest входят в signed envelope | ложное, но корректно подписанное физическое заявление |
| exposure скрыта или округлена | Decimal/Numeric, exact string, category/effect/subject/max loss/basis refs | неверная policy может разрешить слишком высокий предел |
| независимые approvals теряются | role-bound approvers/attesters подписаны вместе с результатом | сговор разных персональных учётных записей |
| ответственность «повисает в воздухе» | явный список next responsible; affected federation nodes перечисляются все | фактическое принятие физической сохранности требует отдельного custody workflow |
| новый payload выдаётся за старый формат | v2 identifier; v1 events не переписываются | legacy history требует операторской классификации |
## Полномочия и физическая сохранность Slice 35

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| recovery захватывает учётную запись без личной ответственности | персональный requester, независимый approver, evidence, target member и обязательная смена пароля входят в signed assurance | сговор requester и формально независимого approver |
| break-glass превращается в постоянную или делегируемую власть | allowlist ролей, bounded expiry, permanent-role approver, запрет делегирования и подписанный revoke | аварийная роль может быть злоупотреблена в пределах короткого окна |
| технический user становится безымянной стороной | target security authority обязан иметь связанный member | bootstrap/system accounts требуют отдельной machine-authority модели |
| товар меняет хранителя до его согласия | hold, independent inventory, approval и личное acceptance; lot custodian меняется атомарно с transfer event | ложное physical evidence при сговоре участников |
| custody exposure скрыта | maximum loss назначения, количество каждой партии и unit подписываются | неверно заданный лимит исходного назначения |
| отказ или снятие hold теряют следующего ответственного | reject/decline/block/release возвращают next step кооперативу | кооператив может организационно не назначить нового кандидата вовремя |

## Санкции и кризисные решения Slice 37

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| санкция становится безымянным автоматическим наказанием | личный requester, независимый decider, subject, evidence и appeal path входят в signed assurance | сговор участников процедуры и ложные доказательства |
| отмена решения переписывает неудобную историю | revoke/correction/rehabilitation создают новые события, исходные immutable | неверная операторская интерпретация legacy history |
| кризисный мандат расширяется без контроля | proposer/activator/controller, scope, review, expiry и safe close подписаны | формально допустимый, но чрезмерно широкий исходный scope |
| распределение превышает физический остаток | verified snapshot, row lock, exact Decimal/unit и concurrency test | ложный физический пересчёт при сговоре |
| бумажная форма теряет владельца | serial/checksum/expiry и assigned member входят в next responsibility | физическая утрата оригинала до reconciliation |

## Управление ролями Slice 36

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| роль выдаётся безымянной технической записи | target обязан быть active member; actor обязан иметь permanent assignment | machine authority требует отдельной модели |
| администратор сам создаёт привилегированную власть | self-assignment запрещён, запрос требует другого personal approver | сговор двух людей |
| решение теряет инициатора | requester подписывается как attester, decider как approver | ложные основания могут быть согласованно подписаны |
| обычная роль активируется без владельца | target member становится `next_responsible` в том же signed event | получатель может не приступить к обязанностям |
| отказ или отзыв оставляет scope без ответственного | `next_responsible` возвращается кооперативу или локальному узлу | организационная задержка нового назначения |

## Ответственность внешнего узла Slice 38

| Угроза | Контроль | Остаточный риск |
|---|---|---|
| внешний узел действует как безымянный сервер | active named owner/technical/security/business/auditor parties входят в next responsibility | ложная идентификация или сговор всех ответственных |
| trust или лимит меняется без следа | proposer/activator, terms hash, exact maximum loss и unit входят в signed assurance | ошибочно утверждённый чрезмерный лимит |
| bond создаёт неограниченную ответственность пайщиков | amount, protected amount и bounded maximum loss подписаны; ordinary shares excluded policy сохраняется | юридическая исполнимость зависит от пилотной юрисдикции |
| скомпрометированный ключ тихо заменяется | incident, old/new или continuity proof, независимое решение и fingerprints подписаны | компрометация runtime key вместе с независимыми аккаунтами |
| revoke стирает прежние полномочия | suspend/quarantine/revoke/rehabilitate являются новыми immutable событиями | внешняя сторона может не получить revocation до синхронизации |
| offline окно отвязано от контрагента | close требует external node, лимиты и reconciliation входят в assurance | физическая задержка обмена пакетами в пределах утверждённого окна |
