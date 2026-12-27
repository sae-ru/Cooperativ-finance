# Экономика без денег

### Economy Without Money

**Cooperative Clearing**

[Русский](#русский) | [English](#english)

## Русский

**Cooperative Clearing** - открытая local-first система для обмена товарами и услугами между кооперативами, фермерами, мастерскими, перевозчиками и местными сообществами. Она помогает продолжать хозяйственный обмен, даже когда обычные платежные сети, банки или связь работают нестабильно.

Человек видит простой рынок: выбирает молоко, гвозди, капусту или другой товар, указывает количество и место доставки, а система ищет предложения на доступных узлах. Цена показывается сразу вместе с логистикой и обязательными сборами. После подтверждения товар и доставка резервируются, а действия участников попадают в подписанный журнал.

### Что дает система

- локальную работу узла без постоянного Интернета;
- поиск товаров и доставки по федерации независимых серверов;
- детерминированный клиринг встречных обязательств;
- понятную цепочку персональной ответственности на каждом этапе;
- ограниченную ответственность паями только по заранее принятому риску;
- отдельный контур добровольной помощи без долга и покупки репутации;
- роли, права, независимые проверки, споры и апелляции;
- объяснимые сигналы аномалий с временным удержанием и независимым решением;
- подписанные события, доказательства и восстановление после разрыва связи;
- русский и английский интерфейс, светлую и темную темы;
- Docker-развертывание на Linux и лицензию MIT.

### Запуск одной командой

Для деморежима нужен только Docker Desktop на Windows либо Docker Engine с Compose на Linux. Production verifier дополнительно требует Python 3.

```bat
start.bat
```

```bash
sh ./start.sh
```

Обе команды создают конфигурацию и секреты, собирают контейнеры, применяют миграции, загружают демоданные и проверяют готовность узла. После запуска откройте `http://127.0.0.1:8080`. Демо-логины и пароли приведены в [руководстве по развёртыванию](docs/deployment.md#демонстрационные-учетные-записи).

Production-режим не собирает локальный исходный код и не запускается поверх демоузла. Для чистого узла передайте подписанный offline bundle, независимо полученный public key, ожидаемый release и утверждённый SHA-256 license policy:

```bat
start.bat production <bundle-directory> <public-key> <release> <policy-sha256>
```

```bash
sh ./start.sh production <bundle-directory> <public-key> <release> <policy-sha256>
```

Команда проверяет подпись и полный состав bundle, загружает образы, создаёт случайные начальные пароли и запускает Compose только с `--no-build --pull never`. Проверенные абсолютные пути bundle/public key и policy hash сохраняются для последующих backup/update.

### Простой путь покупки

1. Откройте **Рынок**.
2. Выберите популярный товар или введите название.
3. Укажите количество и место доставки.
4. Сравните карточки по полной цене с доставкой.
5. Нажмите **Зарезервировать** и подтвердите резервирование в разделе **Мои заказы**.

### Документация

- [Концепция и границы системы](docs/concept.md)
- [Руководство пользователя](docs/user_guide.md)
- [Установка и эксплуатация](docs/deployment.md)
- [Архитектура](docs/architecture.md)
- [Архитектура интерфейса](docs/gui_architecture.md)
- [Алгоритм клиринга](docs/clearing_algorithm.md)
- [Экономическая устойчивость и стресс-тесты](docs/clearing_stress.md)
- [Управление ликвидностью и динамическими лимитами](docs/liquidity_limits.md)
- [Коллективный резерв и стресс-тест совместного дефолта](docs/collective_reserve.md)
- [Динамический размер фонда, лимиты выплат и восстановление после серии кризисов](docs/adaptive_reserve.md)
- [Просроченные долги и кризис во время пополнения фонда](docs/prolonged_distress.md)
- [Графики погашения, частичные лимиты и выход из просрочки](docs/debt_workout.md)
- [Подбор встречных заказов с учётом мощности и выплат поставщиков](docs/demand_optimization.md)
- [Производственный план, общее сырьё и оборудование, себестоимость и платежи за 84 дня](docs/production_planning.md)
- [Воспроизводство ресурсов, финансирование цикла и подбор новых повторных заказов](docs/production_cycle.md)
- [Производственные цепочки внутри кооператива, заработок покупателей и срыв поставки после аванса](docs/internal_supply.md)
- [Поэтапное финансирование, защита авансов и восстановление выпуска](docs/staged_recovery.md)
- [Резерв восстановления, запасные поставщики и повторные срывы](docs/production_continuity.md)
- [Устойчивость производства, накопление резерва и диверсификация на 12–24 месяца](docs/production_resilience.md)
- [Как выбрать встречную поставку и проверить риск цепочки неплатежей](docs/payment_dependencies.md)
- [Федеративный поиск каталога](docs/federated_catalog_search.md)
- [Администрирование пользователей, ролей и прав](docs/admin_console.md)
- [Безопасность учётной записи](docs/user-guide/account-security.md)
- [Как добавить язык интерфейса](lang/README.md)
- [Полный индекс документации](docs/README.md)

> Система является инженерной основой для пилотов. Экономические лимиты, правила ответственности и юридически значимые процедуры должны быть утверждены участниками и проверены для конкретной юрисдикции до реального использования.

## English

**Cooperative Clearing** is an open local-first system for exchanging goods and services among cooperatives, farmers, workshops, carriers, and local communities. It is designed to keep practical trade moving when normal payment networks, banks, or connectivity become unreliable.

A person sees a simple marketplace: choose milk, nails, cabbage, or another product, enter the quantity and delivery area, and let the system search reachable nodes. The delivered price includes logistics and mandatory fees. After confirmation, goods and delivery are reserved, while participant actions are recorded in a signed journal.

### What the system provides

- local node operation without permanent Internet access;
- product and delivery search across a federation of independent servers;
- deterministic clearing of mutual obligations;
- an explicit chain of personal responsibility at every stage;
- share-backed liability limited to risks accepted in advance;
- a separate voluntary aid circuit that creates neither debt nor reputation;
- roles, permissions, independent checks, disputes, and appeals;
- explainable anomaly signals with temporary holds and independent decisions;
- signed events, evidence, and recovery after connectivity loss;
- Russian and English UI with light and dark themes;
- Linux Docker deployment under the MIT license.

### One-command startup

Demo mode only requires Docker Desktop on Windows or Docker Engine with Compose on Linux. The production verifier additionally requires Python 3.

```bat
start.bat
```

```bash
sh ./start.sh
```

Both commands create configuration and secrets, build containers, apply migrations, load demo data, and verify node readiness. Then open `http://127.0.0.1:8080`. Demo credentials are listed in the [deployment guide](docs/deployment.md#demo-accounts).

Production mode neither builds local source nor starts over a demo node. On a clean node, provide the signed offline bundle, an independently obtained public key, the expected release, and the approved license-policy SHA-256:

```bat
start.bat production <bundle-directory> <public-key> <release> <policy-sha256>
```

```bash
sh ./start.sh production <bundle-directory> <public-key> <release> <policy-sha256>
```

The command verifies the signature and complete bundle inventory, loads the images, creates random bootstrap passwords, and starts Compose only with `--no-build --pull never`. Verified absolute bundle/public-key paths and the policy hash are persisted for later backup/update operations.

### Simple buying flow

1. Open **Market**.
2. Choose a popular product or type its name.
3. Enter the quantity and delivery area.
4. Compare product cards by the full delivered price.
5. Select **Reserve** and confirm reservations under **My orders**.

### Documentation

- [System concept and boundaries](docs/concept.md)
- [User guide](docs/user_guide.md)
- [Installation and operations](docs/deployment.md)
- [Architecture](docs/architecture.md)
- [Interface architecture](docs/gui_architecture.md)
- [Clearing algorithm](docs/clearing_algorithm.md)
- [Federated catalog search](docs/federated_catalog_search.md)
- [User, role, and permission administration](docs/admin_console.md)
- [Account security](docs/user-guide/account-security.md)
- [Adding an interface language](lang/README.md)
- [Complete documentation index](docs/README.md)

> The system is an engineering foundation for pilots. Economic limits, liability rules, and legally significant procedures must be approved by participants and reviewed for the applicable jurisdiction before real-world use.

## License

Source code is distributed under the [MIT License](LICENSE).
