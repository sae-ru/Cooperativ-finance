# Руководство пользователя / User Guide

[Русский](#русский) | [English](#english) | [Главная / Home](../README.md)

## Русский

Начните с [одного заказа за 15 минут](user-guide/first-lesson.md). В [тренажёре](user-guide/practice.html) можно менять объём приёмки, лимит зачёта и деньги покупателя. Скачайте HTML и откройте его в браузере. Подключение к узлу не требуется.

### Первый вход

1. Откройте адрес узла, обычно `http://localhost:8080` в локальной установке.
2. Введите логин и временный пароль, полученные у администратора.
3. Если система попросит, сразу задайте новый пароль.
4. Переключатель языка и кнопка светлой/темной темы всегда находятся в правом верхнем углу.

Меню показывает только разделы, доступные вашей роли. Отсутствие кнопки обычно означает, что действие должен выполнить другой ответственный человек.

Подключение второго фактора, подтверждение важных действий и восстановление при потере телефона описаны отдельно: [безопасность учётной записи](user-guide/account-security.md).

### Мой кабинет

После входа обычный пайщик попадает на **Главную**. Здесь собрана его собственная, а не общая статистика узла:

- имя, логин, кооператив, номер пайщика и дата вступления;
- остаток выбранного счёта, доступная, защищённая и заблокированная части. При нескольких счетах переключайте их в верхней панели. Основной и гарантийный счета показываются раздельно.
- уже исполненная выручка, ожидаемые поступления и сумма, которую должен исполнить сам пайщик;
- все прежние предложения, включая снятые и истёкшие;
- мои заказы и заказы других участников по моим предложениям;
- открытые обязательства, сроки и возможность взаимозачёта;
- поручительства и иное паевое обеспечение риска;
- основание каждого начисления, версия политики, её контрольный хеш и максимальная допустимая экспозиция.

Паевой капитал и оценка товара не смешиваются. Вклад появляется только по записи-основанию кооператива. Оценку товара или услуги задаёт поставщик; доставка и обязательные сборы показываются отдельно. Подтверждение обмена создаёт сделку и обязательства, но не списывает основной пай как внутреннюю валюту.

Кнопки **Предложить товар или услугу**, **Найти нужное** и **Мои сделки** ведут прямо к соответствующему действию.
### Заказать молоко, гвозди или другой товар

1. Откройте **Рынок** и вкладку **Товары**.
2. Нажмите популярный товар или введите название в поле **Товар**.
3. Укажите количество, единицу измерения и район или населённый пункт доставки. На этом шаге точный домашний адрес не публикуется.
4. Нажмите **Найти товары**.
5. Сравните карточки. Крупная сумма **Стоимость с доставкой** уже включает товар, логистику и обязательные сборы.
6. Проверьте продавца, доступный остаток, минимальную партию, срок доставки и отметку проверенного источника.
7. Нажмите **Зарезервировать** на подходящей карточке.
8. В окне оформления укажите точный адрес доставки, имя и телефон получателя, а при необходимости инструкции для въезда или разгрузки. Эти сведения не попадают в общий каталог.
9. Откройте **Мои заказы**. Проверьте сохранённую точку доставки, последовательно зарезервируйте товар и доставку, затем нажмите **Подтвердить обмен**.
10. В разделе **Сделки** проверьте товар, поставщика, сумму в единице договора и статус **Обмен подтверждён**.

Резервирование не списывает членские паи. Стоимость предложения в COOP учитывается отдельно. В кабинете остатки по договорам включают ещё не принятые части. В выписке после зачёта можно проверить отдельно признанную сумму и условную часть. Даже после подтверждения заказа за поставку нужно отчитаться, а получателю нужно подтвердить приёмку.

Если связь оборвалась, заказ не исчезает. Его статус остается в **Моих заказах**, и разрешенное действие можно повторить. Не создавайте второй заказ, пока не проверили первый.

### Предложить молоко, капусту или другой товар

Право `EXCHANGE_PARTICIPANT` позволяет пайщику искать нужное и публиковать собственные предложения. Публикацию подписывает сам участник, поэтому она связана с конкретным человеком и остаётся в истории после снятия.

1. Убедитесь, что товар действительно существует или что вы реально можете выполнить услугу в указанный срок. Для промышленной эксплуатации партия, хранение и качество дополнительно подтверждаются ответственными лицами.
2. На **Главной** нажмите **Предложить товар или услугу** либо откройте **Рынок** и вкладку **Предложить**.
3. Выберите **Товар** или **Услуга**. Укажите простое название, понятное другим людям.
4. Выберите единицу: килограммы, литры, штуки или часы.
5. Укажите доступное количество, минимальную партию, оценку за единицу, публичный район и срок действия.
6. Ниже укажите приватную точку забора: точный адрес, имя ответственного, телефон и инструкции для подъезда. Эти данные увидят только стороны подтверждённой сделки и назначенный перевозчик.
7. При необходимости выберите фотографию JPEG, PNG или WebP. До публикации показывается предварительный просмотр; файл сохраняется как отдельное проверяемое доказательство.
8. Проверьте форму и нажмите **Опубликовать предложение**.
9. Вернитесь на **Главную**: предложение появится в **Моих предложениях** вместе с адресом забора. Там его можно снять, не удаляя историю.

Если публикация недоступна, учётная запись не связана с активным пайщиком либо право участника рынка отозвано. Администратор проверяет это в разделе **Доступ**.

### Что означают статусы покупки

| Статус | Что происходит | Что делать |
|---|---|---|
| Оформление начато | создано намерение купить | зарезервировать товар |
| Товар зарезервирован | продавец удерживает нужное количество | зарезервировать доставку |
| Готово к подтверждению | товар и доставка удерживаются | проверить итог и подтвердить |
| Узлы подтверждают | идет межузловая фиксация | дождаться или безопасно повторить подтверждение |
| Резервы освобождаются | выполняется отмена | дождаться завершения |
| Обмен подтверждён | подписанные резервы зафиксированы | открыть **Сделки** и перейти к исполнению и приёмке |
| Отменено или истекло | сделка не состоялась | при необходимости начать заново |

### Сделка с отдельным логистом

Подробный реально пройденный пример со скриншотами: [доставка молока отдельным логистом](user-guide/logistics-provider-transaction.md).

Логист находит товар на рынке, публикует подписанный расчёт конкретного маршрута и заранее указывает стоимость, сроки, вместимость и предел ответственности. Покупатель видит доставку отдельно от товара, резервирует её и подтверждает общий обмен. После этого система автоматически создаёт рейс и назначает его подписавшему расчёт перевозчику. Логист отдельно подтверждает принятие, погрузку и доставку; для двух физических этапов требуются разные акты. После отметки логиста **Доставлено** продавец открывает **Сделки**, прикладывает фото или акт и нажимает **Товар передан**. Покупатель проверяет груз, указывает фактически принятое количество и состояние, прикладывает своё подтверждение и нажимает **Подтвердить получение**. Недостача, повреждение или отказ фиксируются явно и не превращаются в молчаливое полное исполнение.

### Проверочный путь «молоко на гвозди»

Подробный реально пройденный пример со скриншотами: [получить ремонт компьютера за молоко](user-guide/computer-repair-for-milk.md).

1. `registrar` регистрирует фермера, переводит его в статус **Активен** и оформляет членство.
2. `security` создаёт связанную с фермером учётную запись и выбирает профиль **Также предлагать свои товары**.
3. `auditor` независимо одобряет право публикации.
4. Фермер входит по временному паролю, меняет его и во вкладке **Предложить** публикует 100 литров молока.
5. Во вкладке **Товары** фермер выбирает **Гвозди**, указывает 100 штук и сравнивает полную стоимость с доставкой.
6. В **Моих заказах** фермер резервирует товар, затем доставку и подтверждает обмен.
7. В **Сделках** фермер видит **Обмен подтверждён**. Условия зафиксированы. После передачи гвоздей фермер отмечает фактически принятый объём и прикладывает подтверждение.

Публикация молока создаёт предложение. После заказа и приёмки возникает подтверждённое требование к покупателю. Зачёт возможен только при наличии совместимых встречных требований или замкнутой цепочки. Остаток остаётся за должником.

### Как проверить остаток и договориться о платеже

1. В **Сделках** сравните принятое количество с актом. Если привезли 70 из 100 кг, примите фактические 70 кг и укажите расхождение. [Пример с перевозчиком](user-guide/logistics-provider-transaction.md) показывает обе стороны передачи.
2. В выписке сверьте стоимость принятой части, подтверждённые оплаты и завершённые зачёты. Для 70 кг по 2 с оплатой 20 и прежним зачётом 10 остаток равен 110. Предварительный расчёт его не меняет.
3. Если срок прошёл, откройте **Сделки → Просроченные расчёты → График погашения**. Предложение доступно для полностью признанной делимой суммы без спора и ожидающего подтверждения. [Условия и сроки](debt_workout.md) объясняют и другие причины отказа.
4. Проверьте ближайшую дату по UTC. После платежа должник сообщает об исполнении, кредитор подтверждает получение с документом. До этого долг сохраняется.

### Как проверить следующий заказ

Если ваша роль даёт доступ к разделу **Риск и паи**, начните с **Встречного спроса**. Проверьте, кто действительно нуждается в товаре и сохранится ли выпуск у прежнего поставщика. В **Производственном цикле** сравните план на три периода и [долгосрочный сценарий](production_resilience.md). Найдите первый месяц остановки, участника и причину. Вклад в [общий резерв](collective_reserve.md) подтверждается отдельно. Сценарий не распоряжается средствами.

### Как проверить, кто покрывает убыток

В **Риск и паи → Компенсации** откройте **Стресс-тест покрытия убытков**. Нажмите **Сравнить очередность**. Из 120 уже возвращено 20. В первой строке роль покрывает 60, должник 30, поручители вместе 10. Поставьте флажок **Апелляция не завершена** и повторите расчёт. Все очереди должны остановиться. Сравнение не создаёт перевода.

В реальном деле сверьте [основание, сумму и получателя](loss_coverage.md). Пока получатель лично не принял перевод, сумма удерживается. Если нажать «Принять» дважды, дополнительной выплаты не будет.

### Сможет ли фонд выплатить остаток

Откройте **Риск и паи → Страхование → Серия страховых случаев**. Сохраните номер опыта 42, срок 60 месяцев и обе галочки. Нажмите **Сравнить четыре сценария**. Передвиньте ползунок на месяц 60. Новых случаев уже нет, а фонд всё ещё платит 65 по старым заявлениям. Снимите флажок переноса и сравните непокрытый убыток.

Для реальной выплаты сначала дождитесь окончательного личного расчёта. Назначение резервирует сумму. После внешнего перевода приложите платёжный документ. Для восполнения личного обеспечения внесите средства на исходный счёт по отдельному документу. [Пошаговый пример с двумя выплатами](mutual_insurance.md).

### Не помешает ли взнос расплатиться с поставщиком

В той же серии откройте **Взносы и платёжеспособность**. Верните обе галочки и сравните способы сбора. Нажмите **Поровну**. В шестом месяце взнос 6 оставил участнику 28 при счёте 30. Выберите **По риску с защитой платежей** и задайте **Дополнительный заказ после срыва** равным 40. Снова сравните способы и выберите защищённый вариант. В месяце 9 не хватает 16, хотя в этом месяце участник ничего не вносил.

Для рабочих данных раскройте **Расчёт по участникам**. Сверяйте вес, доступный предел и фактические деньги. Если план ликвидности истёк, рекомендация равна нулю. Установите в правилах предел 0, чтобы приостановить рекомендации для всех. [Методика и разбор опыта](insurance_premiums.md).

### Хватит ли денег на следующую закупку

1. В блоке **Достаточность фонда и взносы** откройте **Прогноз ликвидности**. Он появляется при наличии правил страхования и плана с назначенным бюджетом. Найдите ближайшую дату дефицита и проверьте срок действия плана.
2. Для ещё не зарегистрированной закупки выберите участника, дату оплаты и сумму. Нажмите **Проверить заказы**. При свободной сумме 60,25, обеих ставках 25%, отсутствии других платежей и достаточной потребности фонда заказ на 20 оставляет резерв 5 и снижает предел взноса с 15,06 до 8,81. Сверьте и остальных участников. Ввод не создаёт сделки и не переводит деньги.
3. В **Серии страховых случаев** выберите **Совместный дефицит** и оставьте исходные параметры. Нажмите **Проверить совместный кризис**. В опыте 42 откроется месяц 4. Из 36 партий продано 10. У покупателей не хватило денег на 10, производители не смогли профинансировать 4, сырья не хватило на 12. Фонд не выплатил 46.
4. Выберите строку без взносов с таким же резервом. Сравните итоговую просрочку и непокрытый ущерб. Установите сокращение поставок сырья в 0 и повторите опыт. Совпадений трёх дефицитов больше нет, хотя отдельные проблемы сохраняются.

[Формулы и результаты серий](liquidity_forecast.md)

### Сколько сырья выкупить и какой взнос останется доступным

1. Откройте **Риск и паи → Страхование → План закупок и взносов**. Нужны правила фонда, план ликвидности и минимум два участника. Проверьте, что у покупателя и производителя открыты бюджеты.
2. Для одного товара укажите цену, стоимость сырья и труда на партию, остаток у поставщика и ожидаемую поставку при срыве. В строке заказа выберите разные стороны. Укажите только уже оплаченное производителем сырьё. При необходимости добавьте ещё одного поставщика.
3. Нажмите **Рассчитать план**. Посмотрите, какая часть потерь связана с покупателем, оборотными средствами или сырьём. Проверьте новые взносы, свободные остатки и дефицит фонда. Эту проверку и отдельную пробу будущего заказа нельзя складывать. Оба расчёта используют один исходный бюджет.
4. Откройте **Серия страховых случаев → Согласованное управление**. При исходных параметрах нажмите **Сравнить стратегии**. В опыте 42 за 60 месяцев выпуск вырастет с 664 до 811 партий. Три дефицита совпадут в семи месяцах вместо четырёх. Переместите ползунок на месяц 9 и проверьте, сколько сырья взято из запаса.
5. Установите вместимость, скидку и замедление сбора в 0. Повторите опыт. Согласованный и динамический варианты со взносами должны совпасть.

[Разбор бюджета столовой и пекарни, формулы и ограничения](production_coordination.md)

### Что делать, если сырья хватило только на часть заказа

1. В **Риск и паи → Страхование → План закупок и взносов** введите заказ столовой у пекарни на три партии по 10. Сырьё стоит 4, труд 2, на рынке есть две партии. Предполагаются достаточные свободные деньги сторон.
2. Включите **Перераспределить остатки**. Оставьте хранение 1, доставку 1 и цену передачи 2. Нажмите **Добавить участника и лимиты**. Выберите мельницу. В поля **Оплачено вне заказов** и **Доступно для передачи или замены** введите по 1. Участнику со своим заказом весь запас указывают в заказе.
3. Нажмите **Добавить связь**. Выберите мельницу как альтернативного поставщика и пекарню как исходного производителя. Разрешите передачу сырья и рассчитайте план. При допуске 0 расчёт исключает передачу, потому что теряет 1. Для повторного опыта измените цену передачи на 3. Если пекарне хватает 6 сверх защищённых сумм, можно выпустить третью партию.
4. Для проверки замены укажите мельнице дополнительную мощность 1 и включите **Разрешить замену поставщика**. Посмотрите, кто выполнит заказ, сколько останется на складе и нет ли неоплаченного хранения. Подтвердите наличие сырья, качество, стоимость и согласие сторон до любых реальных действий.
5. Откройте **Серия страховых случаев → Перераспределение запасов → Сравнить стратегии**. С исходными параметрами за 60 месяцев вариант с лимитом даёт 815 партий против 643. В **Проверке по участникам** найдите трёх участников, у которых в десятом месяце нарушен нулевой допуск. Сравните максимальное отставание и итоговую разницу.

[Как учитываются хранение, доставка и положение каждого участника](redistribution.md)

### Как проверить компенсации и защиту следующей покупки

1. Откройте **Риск и паи → Страхование → Серия страховых случаев → Компенсации и выгода**. Оставьте 60 месяцев, номер календаря 42 и исходные параметры. Нажмите **Сравнить стратегии**.
2. В строке **С выплатами и взносами** откройте **Выплаты и защита каждого участника**. У покупателя №4 первый месяц нехватки денег — 53-й. Общая оценка его имущества может быть положительной, пока денег на следующую покупку не хватает.
3. Измените **Предел резерва в ценах партии** с 2 на 6. Повторите расчёт. В этом опыте защищённая сумма сохранена у всех. Из собранных 168 единиц компенсации составили 27, равные доли — 81, в резерве осталось 60.
4. Для расчёта на своих бюджетах вернитесь в **План закупок и взносов → Перераспределить остатки** и включите **Распределить дополнительную выгоду**. Сравните прямые потери и итог после выплат у каждой стороны. Расчёт ничего не списывает.

[Разбор по участникам и ограничения метода](gain_sharing.md)

### Как проверить, кому выгодна смена правил

1. В **Серии страховых случаев** нажмите **Адаптивный резерв**. В поле **Число месяцев** введите 12, в поле **Номер опыта** — 102. Нажмите **Сравнить стратегии**. Из вариантов со взносами лучший допустимый результат — 271 партия вместо 264.
2. Нажмите на название стратегии. В разделе выплат найдите максимальную цель резерва и сумму, переданную в страховой фонд. Взнос из маржи уже включён в общий сбор. В таблице участников он показан отдельно для сверки.
3. Повторите расчёт на 60 месяцев с номером опыта 42. Посмотрите столбец **Проверка условий**. У покупателей выросли отказы по бюджету, у одного нарушена личная защита. Чтобы проверить влияние резерва, увеличьте его предел с 2 до 6 и сравните число месяцев нехватки денег.
4. Для проверки своего заказа включите **Адаптивный резерв** после **Распределить дополнительную выгоду** в плане закупок. Новый расчёт начинается с нуля. Никакие платежи не отправляются.

[Формула и разбор примеров](adaptive_sharing.md)

### Как проверить возврат заказов

1. Откройте **Серия страховых случаев → Отложенный спрос**. Укажите 60 месяцев и номер опыта 42.
2. Нажмите **Пример возврата заказов**, затем **Сравнить стратегии**. В этом примере каждый четвёртый месяц новых заказов меньше. Покупатель может повторить покупку в течение трёх месяцев после отказа.
3. Сравните строки **Адаптивный резерв со взносами** и **Возврат заказов со взносами**. Возвращено 25 партий, общий выпуск вырос с 726 до 736. Часть немедленных поставок в следующие месяцы не состоялась.
4. Разверните **Сроки и исполнение по покупателям**. Отметьте, у кого заказы окончательно потеряны, а у кого остаётся возможность возврата. Для сравнения установите срок ожидания два месяца и повторите расчёт.
5. Измените цену замораживания со 100 до 0 базисных пунктов. При тех же условиях сумма в кассе сохраняется. Меняется оценка маржи после затрат.

[Как сверить очередь, отказы и повторные покупки](deferred_demand.md)

### Как проверить, кому достанется партия

1. В **Серии страховых случаев** выберите **Приоритет заказов** и **Пример возврата заказов**. Укажите 60 месяцев, номер опыта 42 и нажмите **Сравнить стратегии**.
2. В таблице возврата при обычной очереди вытеснено 27 новых партий, при защите новых — 8. Восстановлено соответственно 25 и 12. Вторая схема всё ещё теряет пять срочных выдач относительно своего варианта без возврата. Проверьте, почему обе отклонены.
3. Откройте **Защиту по покупателям**. Для проверки первого обращения задайте отдельные месяцы входа и повторите опыт. Сравнивайте выданное с общим количеством заявок каждой группы. Первый заказ может быть и срочным.
4. Верните исходные сроки. Измените долю новых с 5 000 до 10 000 б. п. Посмотрите, сколько старых заявок осталось без исполнения и как изменилась ценность после затрат.

[Пример очереди из трёх партий и формулы сравнения](order_priority.md)

### Как проверить резервирование мощности

1. Выберите **Серия страховых случаев → Прогноз спроса**. Укажите 60 месяцев, номер опыта 301 и нажмите **Пример возврата заказов**, затем **Сравнить стратегии**.
2. На графике сравните пунктирный прогноз с фактическим спросом. Передвиньте ползунок к месяцу 60. В этот месяц заказано 12 партий, для замен использовано четыре места.
3. За весь срок по 16 партиям поставщика заменили в обоих планах. Из старых заказов дополнительно выданы две партии. Проверьте сохранение новых, срочных и первых заказов. Сравните выпуск 689 и 691.
4. Поставьте **Максимум замен на линию** равным нулю и повторите расчёт. Оба варианта дают 673 партии. Для начала работы на реальных данных потребуется обосновать период, минимальные поставки и доход.

[Как рассчитывается квота линии и проверяется возврат](demand_forecast.md)

### Пользователи, роли и права

Учетными записями управляет пользователь с ролью `SECURITY_ADMIN` в разделе **Доступ**:

1. Под логином `registrar` откройте **Участники**, зарегистрируйте человека, активируйте его после проверки и создайте членство.
2. Под логином `security` откройте **Доступ**, выберите участника и задайте ему логин и временный пароль.
3. Выберите простой профиль: **Искать и получать товары за паи** либо **Также предлагать свои товары**.
4. Для продавца под логином `auditor` одобрите право публикации в блоке **Ожидают независимого решения**.
5. Передайте человеку логин и временный пароль. При первом входе он обязательно заменит пароль.
6. Для прекращения доступа отключите учетную запись или отзовите роль. История действий не удаляется.

Подробности: [административная консоль](admin_console.md).

### Проверка аномалий для риск-менеджера и аудитора

1. Под ролью `RISK_ADMIN` откройте **Проверка аномалий**, выберите кооператив и период, затем нажмите **Запустить проверку**.
2. Откройте сигнал и прочитайте отдельно **Что обнаружено** и **С каким порогом сравнили**. Сигнал не означает, что нарушение доказано.
3. Человек, запустивший проверку, передаёт сигнал другому сотруднику с ролью `AUDITOR`.
4. Аудитор нажимает **Взять на проверку**, проверяет первичные документы и загружает файл-доказательство.
5. Аудитор пишет понятное обоснование и выбирает **Снять удержание** либо **Подтвердить риск**. Решение без доказательства не сохраняется.

Пока сигнал `HOLD` открыт, связанная автоматическая операция недоступна. Не
обходите удержание новым аккаунтом или другим экраном: исправьте исходные данные
или передайте спор в установленную процедуру.
### Простые правила безопасности работы

- не передавайте пароль другому человеку;
- перед подтверждением читайте количество, срок, итоговую цену и свою ответственность;
- не подтверждайте получение до фактической приемки товара;
- прикладывайте доказательства качества и передачи там, где их требует форма;
- при расхождении остановите процесс и откройте спор, а не исправляйте старую запись вручную;
- при плохой связи сначала проверьте текущий статус, затем повторяйте действие.

### Личная адресная книга

1. На **Главной** найдите раздел **Мои адреса** и нажмите **Добавить адрес**.
2. Дайте точке короткое понятное имя: **Ферма**, **Дом**, **Склад** или своё.
3. Выберите назначение: забор, доставка или оба варианта. Укажите публичный район для расчёта маршрута, точный адрес, контакт, телефон и инструкции.
4. При необходимости сделайте точку основной для забора или доставки. Основная точка подставляется автоматически, но перед публикацией или заказом её можно заменить и проверить.
5. В форме предложения выберите сохранённую точку забора. В поиске товара сначала выберите точку доставки, чтобы логистика считалась для правильного района.
6. Изменение адресной книги не переписывает старые предложения и заказы: в каждом из них хранится собственная копия адреса. Удаление точки архивирует её и также не портит историю.

Точный адрес и телефон не публикуются в общем каталоге. После подтверждения обмена их видят только продавец, покупатель, назначенный перевозчик и явно уполномоченный контролёр.

Иллюстрированный пример по всем трём ролям: [адреса забора и доставки](user-guide/addresses-and-delivery.md).

## English

### First sign-in

1. Open the node address, usually `http://localhost:8080` for a local installation.
2. Enter the login and temporary password provided by an administrator.
3. Set a new password immediately when prompted.
4. Language and light/dark theme controls are always in the top-right corner.

The menu shows only sections available to your role. A missing button usually means that another responsible person must perform the action.

### My account

An ordinary member lands on **Home** after signing in. It shows the member's own position rather than node-wide statistics:

- name, login, cooperative, member number, and joining date;
- total, available, protected and reserved shares for the selected account. Use the account selector in the top panel to switch between primary and guarantee balances.
- settled earnings, expected incoming value, and the amount the member still owes;
- all previous offers, including revoked and expired ones;
- my orders and orders placed against my offers;
- open obligations, due dates, and clearing eligibility;
- guarantees and other share-backed exposure;
- the source of each contribution, policy version, control hash, and maximum exposure.

Share capital and offer valuation are separate. A contribution exists only because of a cooperative source record. The supplier sets the goods or service valuation; logistics and mandatory fees remain visible. Confirming an exchange creates a deal and obligations, but it does not spend primary shares as an internal currency.

The **Offer goods or a service**, **Find what I need**, and **My deals** buttons go directly to those tasks.

### Personal address book

1. On **Home**, find **My places** and select **Add place**.
2. Give it a short name such as **Farm**, **Home**, or **Warehouse**.
3. Choose pickup, delivery, or both. Enter the public routing area, exact address, contact, phone, and access instructions.
4. Optionally make it the default pickup or delivery point. The default is filled automatically and can still be checked or replaced before confirmation.
5. Select a saved pickup point while publishing an offer. Select the delivery point before searching so the logistics quote uses the correct public area.
6. Editing or archiving a place never rewrites an existing offer or order. Each transaction stores its own address snapshot.

Exact addresses and phone numbers are not published in the shared catalog. After confirmation, only the supplier, recipient, assigned carrier, and explicitly authorized controller may see them.

See the illustrated three-role walkthrough: [pickup and delivery addresses](user-guide/addresses-and-delivery.md#english-summary).

### Order milk, nails or other goods

1. Open **Market** and the **Goods** tab.
2. Select a popular product or type its name under **Product**.
3. Enter the quantity, unit, and delivery area.
4. Select **Find products**.
5. Compare product cards. The large **Total with delivery** already includes goods, logistics, and mandatory fees.
6. Check the seller, available stock, minimum order, delivery time, and verified source mark.
7. Select **Reserve** on the appropriate card.
8. Open **My orders**. Reserve goods and delivery in sequence, then select **Confirm exchange**.
9. Open **Deals** and check the product, supplier, amount in the agreed unit and **Exchange confirmed** status.

A reservation does not debit membership shares. COOP prices are shown separately. Contract balances include items awaiting acceptance. Clearing statements for linked purchases show recognized and conditional amounts separately. The supplier still has to deliver and the recipient has to confirm acceptance.

If connectivity is interrupted, the order remains under **My orders** with its current status. Retry the allowed action there. Do not create a second order before checking the first one.

### Offer milk, cabbage, or another product

The `EXCHANGE_PARTICIPANT` permission lets a member search the market and publish their own offers. The member signs each publication personally, so it remains tied to a named person and stays in history after revocation.

1. Confirm that the goods exist or that you can perform the service by the stated deadline. In a real pilot, responsible people additionally verify lots, custody, and quality.
2. Select **Offer goods or a service** on **Home**, or open **Market** and the **Offer** tab.
3. Select **Goods** or **Service**, then enter a plain title others can understand.
4. Select kilograms, litres, pieces, or hours.
5. Enter available quantity, minimum order, valuation per unit, pickup area, and expiry.
6. Optionally select a JPEG, PNG, or WebP image. A preview appears before publication, and the file is stored as separate verifiable evidence.
7. Review the form and select **Publish offer**.
8. Return to **Home**. The offer appears under **My offers**, where it can be revoked without deleting its history.

If publishing is unavailable, the account is not linked to an active member or the market permission has been revoked. An administrator checks this under **Access**.

### Purchase statuses

| Status | Meaning | Action |
|---|---|---|
| Checkout started | a purchase intent exists | reserve goods |
| Goods reserved | the seller holds the required quantity | reserve delivery |
| Ready to confirm | goods and delivery are held | review the total and confirm |
| Nodes are confirming | inter-node commit is running | wait or safely retry confirmation |
| Releasing reservations | cancellation is running | wait for completion |
| Exchange confirmed | signed reservations are committed | open **Deals** and continue fulfillment and acceptance |
| Cancelled or expired | the transaction did not complete | start again when needed |

### Transaction with a separate carrier

See the illustrated walkthrough: [milk delivery by a separate logistics provider](user-guide/logistics-provider-transaction.md#english-summary).

The carrier finds goods in the market and publishes a signed quote for a specific route, including valuation, dates, capacity, and liability limit. The buyer sees logistics separately, reserves it, and confirms the combined exchange. The system then creates a route assigned to the carrier who signed the selected quote. Acceptance, pickup, and delivery are recorded separately, with distinct evidence for the two physical handovers. After the carrier reports delivery, the supplier records **Goods handed over** with evidence. The recipient inspects the load, records the quantity actually received and its condition, adds receipt evidence, and selects **Confirm receipt**. A shortage, damage, or rejection is stored explicitly instead of silently closing the full obligation.

### Verification path: milk for nails

1. `registrar` registers the farmer, moves them to **Active**, and creates membership.
2. `security` creates an account linked to the farmer and selects **Also offer own goods**.
3. `auditor` independently approves publishing permission.
4. The farmer signs in with the temporary password, changes it, and publishes 100 litres of milk under **Offer**.
5. Under **Goods**, the farmer selects **Nails**, enters 100 pieces, and compares delivered totals.
6. Under **My orders**, the farmer reserves goods, reserves delivery, and confirms the exchange.
7. In **Deals**, **Exchange confirmed** means the parties have committed their reservations. After handover, the farmer records the actual quantity accepted and attaches evidence.

Listing milk creates an offer. After the buyer orders and accepts it, the supplier has a confirmed claim. Clearing requires reciprocal claims or a closed cycle in compatible units. The debtor remains responsible for any outstanding amount.

### Check an outstanding balance

For 70 accepted kilograms at 2 per kilogram, subtract confirmed direct payments of 20 and previous final offsets of 10. The balance is 110. A preview leaves it unchanged. If the claim is overdue, check eligibility for a repayment schedule in **Deals**. The creditor must agree before the first instalment day begins in UTC. Report payments already made and have the creditor confirm receipt with evidence. A new schedule preserves the original debt and its age.

### Check the next order

With the appropriate risk permissions, check buyer demand and the effect on the original supplier. Compare the three-period production plan with the 12–24 month scenario. Identify the first missed batch and the member short of cash, stock or capacity. Forecasts do not spend reserves or place orders.

### Check who covers a loss

Open **Compensation → Loss coverage stress test** and compare the sample amounts. Recovering 20 out of 120 leaves 100. In the first row, the role bond covers 60, the debtor covers 30 and the sureties cover 10 together. Mark the appeal as pending and run it again. All payments should pause. The exercise creates no transfers. For an actual claim, check the recipient and the pending amount before confirming. Only the recipient can accept a transfer.

### Check whether the insurance fund can recover

Open **Insurance → Series of insurance claims**. Keep seed 42 and 60 months, with both boxes checked. Compare the four scenarios. Move to month 60. There are no new losses, yet the fund pays 65 towards earlier claims. Disable carry-over and compare the remaining loss. In the live ledger, a hold reserves funds until an external transfer is independently confirmed. Restore personal collateral with a separate documented deposit.

### Can a premium displace a trade payment?

Select **Premiums and solvency**, keep both boxes checked, then compare contribution methods. Select **Equal shares**. In month 6 a premium of 6 leaves only 28 to pay an invoice of 30. Set the extra order after a disruption to 40 and compare again. Select **Risk with payment protection**. In month 9 producer 9 falls short by 16 despite paying no premium that month. In the live fund, expand **Breakdown by member** to check each recommendation against the approved budget. A zero premium cap pauses suggestions.

### Can we fund the next purchase?

1. Under **Insurance**, expand **Liquidity forecast**. Approved insurance terms and an assigned liquidity budget are required. Check the plan expiry and the first shortfall date.
2. Enter an unbooked purchase and its payment date. Click **Check orders**. With 60.25 free, both rates set to 25%, no other payments and enough demand for contributions, a purchase of 20 leaves a reserve of 5 and cuts the cap from 15.06 to 8.81. Check other members too. The preview creates no orders or transfers.
3. In **Series of insurance claims**, choose **Combined shortages** and **Simulate combined crisis** with the defaults. Seed 42 opens at month 4. Of 36 lots, 10 sold, buyers lacked funds for 10, producers lacked working capital for 4 and materials ran out for 12. The fund fell short by 46.
4. Compare with the same reserve without premiums. Check final arrears and uncovered losses. Set the material delivery cut to zero and rerun. There are no simultaneous shortages, although individual problems remain.

### How much inventory can members prepay?

1. Open **Insurance → Purchases and premiums**. Check the buyer and producer have approved budgets. Enter price, material and labour costs per lot, supplier stock and stressed delivery volume.
2. Select different parties and enter the producer’s prepaid stock. Use **Add supplier** for another producer. Click **Calculate plan**. Compare current expenses, protected repeat orders, premiums and the remaining gap. Both order previews start from the same budget. Do not add their results together.
3. In **Series of insurance claims → Coordinated management**, click **Compare strategies**. With seed 42 and 60 months, production rises from 664 to 811 lots. Simultaneous shortages occur in seven months instead of four. Inspect prepaid stock used in month 9.
4. Set storage, discount and premium slowdown to zero. Output and losses should now match the dynamic reserve scenario with premiums.

### Users, roles, and permissions

An account with the `SECURITY_ADMIN` role manages access under **Access**:

1. As `registrar`, open **Members**, register the person, activate them after verification, and create membership.
2. As `security`, open **Access**, select the member, and set a login and temporary password.
3. Choose a simple profile: **Find and receive goods for shares** or **Also offer own goods**.
4. For a seller, sign in as `auditor` and approve publishing under **Awaiting independent decision**.
5. Give the person their login and temporary password. They must replace the password at first sign-in.
6. To stop access, disable the account or revoke its role. Action history is never deleted.

See the [administrative console guide](admin_console.md) for details.

### Anomaly review for the risk manager and auditor

1. As `RISK_ADMIN`, open **Anomaly review**, select the cooperative and period, then select **Run review**.
2. Open a signal and read **What was observed** separately from **Compared threshold**. A signal is not proof of wrongdoing.
3. The person who ran the scan hands the signal to another person with the `AUDITOR` role.
4. The auditor selects **Start review**, checks primary records, and uploads an evidence file.
5. The auditor writes a clear rationale and selects **Release hold** or **Confirm risk**. A decision without evidence is rejected.

While a `HOLD` signal is active, its related automatic operation remains
unavailable. Do not bypass the hold through another account or screen; correct
the source facts or use the established dispute procedure.
### Simple operating rules

- never share a password;
- read the quantity, deadline, delivered total, and responsibility before confirming;
- do not confirm receipt before physically accepting the goods;
- attach quality and transfer evidence whenever the form requires it;
- stop and open a dispute when facts differ instead of editing old history;
- after connectivity trouble, check the current status before retrying an action.
## Подключение внешней программы

Этот раздел предназначен для администратора кооператива, а не для обычного
пайщика. Не создавайте для программы учётную запись человека.

1. Войдите пользователем с постоянной ролью `COOPERATIVE_ADMIN` или `SECURITY_ADMIN`.
2. Откройте **Реестры системы -> Интеграции**.
3. Укажите кооператив-владелец, название, ответственного специалиста и его email.
4. Отметьте только реально нужные действия. Для обычного поиска оставьте только **Поиск товаров и услуг**.
5. Укажите конкретный IP или сеть внешней программы, лимит и срок, затем нажмите **Отправить на проверку**.
6. Другой администратор безопасности входит своей учётной записью, открывает ту же вкладку, выбирает **Одобрить** и подтверждает действие шестизначным кодом.
7. Сразу сохраните показанные идентификатор и секрет в secret store внешней программы. После закрытия окна секрет восстановить нельзя.

При подозрении на утечку администратор безопасности использует **Выпустить новый
секрет**. Для немедленной остановки выбирается **Приостановить**, а для
окончательного отключения - **Навсегда отозвать доступ**. Эти действия не
отключают вход сотрудников. Технические и security-инварианты описаны в
[реализованном Slice 24](implemented_slice_24.md).

## Аварийная передача хранения

1. Сначала в административном реестре откройте дело «Смерть или недееспособность» и получите независимое подтверждение.
2. Откройте «Склад и ответственность» -> «Аварийная передача».
3. Выберите прежнего хранителя и склад, кандидата, место, временный срок и основание.
4. Другой контролер входит под своей учетной записью, пересчитывает каждую партию и прикладывает фото или акт.
5. Другой администратор безопасности проверяет результаты и подтверждает решение кодом TOTP.
6. Кандидат входит под собственной учетной записью, проверяет список и срок, прикладывает подписанный акт и нажимает «Принять лично».

До шага 6 товар остается записан за прежним хранителем и не может выдаваться или передаваться обычным путем. При расхождении не исправляйте цифру вручную: дело остановится и создаст запись для разбирательства.

## Проверка узла и диагностический пакет

Раздел **Эксплуатация** видят администратор кооператива, администратор
безопасности и аудитор.

1. Сначала посмотрите общий статус **Готов**, **Требует внимания** или
   **Критично**.
2. Прочитайте пять строк: диск, часы, резервная копия, сертификаты, питание и
   ИБП. В каждой строке написано конкретное действие; внутренние коды знать не
   нужно.
3. Если копия просрочена, выполните штатный backup и дождитесь обновления
   статуса. Не редактируйте `.operations` вручную.
4. Если ИБП не настроен, подтвердите фактическую схему питания с техническим
   владельцем. Не маскируйте предупреждение значением environment.
5. Для обращения в поддержку придумайте отдельную фразу не короче 16 символов,
   введите её дважды и нажмите **Скачать пакет**.
6. Передайте файл `.ccdiag` и фразу разными согласованными каналами. В журнале
   аудита останутся ваш пользователь, время, размер и SHA-256 пакета.

Пакет не содержит логов, персональных данных, паролей, токенов и закрытых
ключей. После расшифровки всё равно обращайтесь с каталогом как с внутренним
операционным материалом.

## Node checks and diagnostic bundle

The **Operations** section is available to the cooperative administrator,
security administrator, and auditor.

1. Read the overall **Ready**, **Needs attention**, or **Critical** status.
2. Review storage, clock, backup, certificates, and power/UPS. Each row gives a
   human action; internal codes are not shown.
3. If the backup is overdue, run the approved backup procedure and wait for the
   status to refresh. Do not edit `.operations` manually.
4. If UPS monitoring is not configured, confirm the real power arrangement with
   the technical owner. Do not hide the warning with an environment override.
5. For a support case, enter the same new passphrase of at least 16 characters
   twice and select **Download bundle**.
6. Send the `.ccdiag` file and passphrase through separate approved channels.
   The audit log records your user, time, encrypted size, and SHA-256.

The bundle excludes logs, personal data, passwords, tokens, and private keys.
Treat the decrypted directory as restricted operational material nevertheless.