# SDKU: пакеты из действующей установки

Источник: `192.168.56.107:/data/manifests/scada`, прочитан по SSH 2026-10-16.
Пароль SSH и значения секретов в комплект не включены. Исходные контейнеры не
изменялись. Core/UI и проверенный runtime поддерживают library defaults.
Текущее состояние установки описано в [CURRENT_STATE](../../CURRENT_STATE.md),
результаты последовательных запусков на101/102/103 — в
[журнале SDKU](../../docs/work/application-libraries/evidence/sdku-sequential-applications-journal.md).
По указанию владельца frontend исключён из текущего прогона.

## Состав

- `application-packages/<name>/1.0.0/` — пакеты приложений, включая пример cspa-impexp для ЦСПА.
- `library-packages/{sdku,cspa}/1.0.0/` — два рецепта с общими пакетами приложений и необязательными слотами.
- `import-catalog.json` — kind/name/version и SHA-256 каждого пакета для импорта.
- `source-inventory.json` — соответствие исходным манифестам, образам и известные
  незаполненные параметры. Image ID — наблюдение источника, не offline image lock.
- `configuration/` — примеры обычных Ansible group_vars и host_vars.

Исключены cadvisor, gitlab-runner, iperf, pgadmin, portainer,
hydro-calculation, hydro-history-and-model, hmi-frontend-hydrocyclone.
Общие HMI-компоненты сохранены, в том числе их прикладные имена ENV с префиксом CSPA.
`ham-backend` и `hmi-frontend-viewer-noszi` сохранены как отдельные альтернативные
пакеты. Не включайте альтернативы одновременно без проверки портов и назначения.
Исправлено имя пакета `kafka-ch-replicator`; ссылка на исходный образ с именем
`kafka-ch-replicatior` сохранена буквально.

### Подключение к СЗИ

Для 16 приложений подготовлены `assets/keycloak-client.json.j2` из исходной БД
Keycloak от 14 октября 2026 года. Состав, соответствие клиентов и результаты
проверки приведены в [SSO clients](sso-clients.md).

В проекте с СЗИ назначьте библиотеке SDKU группу через `bindings.endpoint`
и подключите `bindings.sso` к предоставляемому подключению `szi/sso`.
Пример в `configuration/group_vars.yml.example` использует ID экземпляра
СЗИ `szi`. Подставьте ID из своего проекта. Фронтенды, обращающиеся к СЗИ,
берут адрес прокси из `sso.parameters.proxy_url`. Для `data-manager` можно
задать собственную группу endpoint в overrides или унаследовать группу SDKU.

### Проверенные SDKU/CSPA и alarm-view-service

Библиотеки SDKU/CSPA и общий `alarm-view-service` актуализированы из проверенного
проекта 2026-10-22. Они проверены совместно на 101/102/103: отдельные PostgreSQL
и ClickHouse БД, Kafka topics и Redis names, собственные УЗ PostgreSQL,
ClickHouse, Kafka SCRAM, Redis client и Sentinel. Рецепты библиотек различаются только
именем и `resource_defaults`; приложения остаются общими.

Эта проверенная конфигурация использует Kafka listener `SASL_SSL` с SCRAM-SHA-512,
Redis Sentinel с TLS и Vault KV mount `secret`. Основные и ACK-клиенты Kafka
получают JAAS через аккаунтные Vault bindings. Значения секретов из тестового
проекта сюда не копируются. Endpoint group
`qa-shared-endpoint` в defaults приложения следует заменить для другого
проекта через group_vars. В тесте оба экземпляра имели `-Xmx768m`, Hikari
`maximum-pool-size=10`/`minimum-idle=2`, health timeout 5000ms и readiness
60×5s; CSPA использовал port-1=10022.

[Пример двух экземпляров](configuration/alarm-view-secrets.yml.example) задаёт
пять `generated`-паролей SDKU и пять ручных `runtime_secret_ref` CSPA. Ручные
значения вводятся только в сессию; для standalone Ansible используются обычные
защищённые runtime-входы. ClickHouse `history` объявлен managed, имена PostgreSQL
БД заданы явно. Пример не переносит адреса, runtime/image locks или секреты QA.
Перед использованием замените ссылки deployments/TLS profile и endpoint group
на объекты своего проекта. Режим managed не присваивает существующие чужие БД:
несовпадение ownership marker требует отдельного согласованного исправления.

Реальный React/Wails Apply и существующий Verify библиотек завершились
`SUCCEEDED` с `skipInfraVerify=true`; все шесть Java-процессов получили заданные
значения, 100 проверок Vault/Agent/ENV и 15 прямых сверок ручных паролей прошли,
все шесть health endpoints отвечали `200 / UP`. Подробности и границы приёмки —
в [журнале generated secrets](../../docs/work/application-libraries/evidence/generated-password-journal.md).

Остальные 25 application-пакетов не заменены QA-копиями. Их текущие настройки
SASL/SCRAM сохранены; при их выборе требуется соответствующий Kafka listener
в библиотечных `connection_defaults`. Проверка двух экземпляров не является
приёмкой всех слотов или полной бизнес-обработки. Состояние публикации endpoints
и остановки контейнеров — в
[журнале](../../docs/work/application-libraries/evidence/sdku-cspa-alarm-view-journal.md).

## Структура и переопределения

Владелец уточнил: общие defaults принадлежат библиотеке, собственные — приложению,
переопределения экземпляров находятся только в group_vars.
[План расширения Core/UI](../../docs/work/application-libraries/library-common-defaults-plan.md)
описывает реализованные library defaults и library instance overrides.

```text
application-packages/hmi-backend/1.0.0/
  application.yml
  roles/application_hmi-backend/defaults/main.yml
  roles/application_hmi-backend/templates/compose.yml.j2
  roles/application_hmi-backend/templates/agent.hcl.j2
library-packages/sdku/1.0.0/
  library.yml
  roles/library_sdku/defaults/main.yml
  roles/library_sdku/templates/.base_compose.yml.j2
```

Последовательность Core:

1. Defaults библиотеки: общие environment/parameters.
2. Defaults приложения: собственные ENV/parameters, образ, команда, ports, readiness, secret bindings.
3. `group_vars`: общие `applicationLibraryDeployments.<library>.overrides`.
4. `group_vars`: индивидуальные `applications.<slot>.overrides`.
5. Размещение и его переопределения — membership в host_vars.

Все обычные ENV объявляются в `defaults.environment`: в том числе логические
ID через `{{ application_instance_id }}` и client ID через
`{{ application_instance_id }}-$${SERVER_ID}`. `identity_environment` в SDKU
не используется. Секреты по-прежнему поступают из защищённых Vault bindings.

В `parameters` остаются структурные настройки: `IDENTITY_CLIENT`,
`IDENTITY_GROUPS` библиотеки и `mount_sources`. Скалярные настройки приложения
задаются непосредственно в ENV. URL по умолчанию используют выбранную группу
endpoint; значения каждого ENV можно явно переопределить. Пустые параметры
`DATA_MANAGER_URL_ROOT`, `PUBLIC_HOST`, `URL_ROOT`, `REDIS_SENTINEL_MASTER`
больше не перекрывают вычисляемые или общие значения ENV.

При обновлении существующего проекта перенесите overrides вручную: например,
`parameters.DATA_MANAGER_URL_ROOT` у KNP становится
`environment.EVO_MANAGER_DATA_MANAGER_URL`, а `REDIS_SENTINEL_MASTER` —
`environment.TN_SCADA_REDIS_SENTINEL_MASTER`. Для frontend ENV с адресом
указывается полный URL, а не прежний доменный суффикс. Старые group_vars
автоматически не переписываются; рабочие проекты и серверы этим рефакторингом
не изменяются.

В `platform_library_definition.defaults.environment` находятся общие ENV.
В 26 slots нет overrides; 8 frontend-слотов явно задают inherit_defaults=false.
Собственный JAVA_OPTS сохраняется в defaults соответствующего приложения.
Base Compose получает общую карту через Core projection
`library_runtime.defaults.environment`, без чтения любого application slot.
Backend Compose наследует `backend` и записывает отличия. Frontend использует
отдельный сервис `base`, без backend ENV и Vault Agent.

Общие и индивидуальные переопределения находятся прямо в group_vars, без YAML-якорей.
Пример в
[`configuration/group_vars.yml.example`](configuration/group_vars.yml.example).
UI содержит вкладку «Общие параметры» библиотеки. Наследуемые значения приложения
берутся из свежего Core snapshot; при изменениях/Reset требуется новая проверка
сохранённого проекта. React не вычисляет precedence или Ansible expressions.

Перенос библиотечных defaults меняет digest пакета. Для другой установки лучше
сохранить пакет неизменным и добавить overrides в её group_vars. ID экземпляра
приложения вычисляет Core: `<application>-<library-id>`.

## Vault Agent

Backend entrypoint: `/usr/bin/vault agent -config=/opt/vault/agent.hcl`.
Пакетный `agent.hcl.j2` использует штатный фильтр `platform.core.application_agent_config`.
Agent получает AppRole/политику/путь KV и CA из Core и запускает исходную команду
образа в режиме process supervisor. Frontend сохраняет исходную команду образа.

Секретные переменные передаются дочернему процессу через Agent. Их значений нет
в Compose, package defaults и исходном `.env`. Каждый backend объявляет собственные
managed accounts и grants для используемых БД и Redis client.
Для развёртывания с Sentinel экземпляр дополнительно задаёт его connection alias,
managed account/grants и привязки Sentinel ENV в group_vars; standalone не требует Sentinel.
Secret bindings ссылаются на account/field. УЗ создаёт штатный утверждённый план;
индивидуальные пароли runtime_secret_ref вводятся только через runtime lease.
Имя УЗ по умолчанию выводится из имени экземпляра приложения; параметры экземпляра
можно переопределить в group_vars. Общим остаётся пароль Java stores из PKI binding.

## Импорт в UI

Для Core Verify требуется runtime с новой поддержкой. Старый bundle отклоняет
defaults/inherit_defaults; локальные импорт и Save сами по себе его не обновляют.

В существующем импорте пакета выбрать каталог **`examples/sdku`** как корень
источника, затем kind/name/version и digest из `import-catalog.json`.
Сначала импортировать необходимые приложения, затем `sdku@1.0.0`.
Создать экземпляр библиотеки, выбрать Docker deployment, размещение и bindings;
включать только нужные слоты. Сохранение и Project Verify используют штатные
Core/Go/UI контракты. Никакого специального SDKU-кода в React нет.

## Два набора дампов для «Демонстрационного проекта»

Используйте Installer и Core с поддержкой манифеста `v1alpha6`.
Относительно корня источника `examples/sdku` разложите файлы так:

```text
library-packages/sdku/1.0.0/
  library.yml
  assets/
    model-clean.dump
    model-demo.dump
    ef-store-clean.dump
    ef-store-demo.dump
application-packages/evo-scheduler/1.0.0/
  assets/demo/demo_sdku.xlsx
```

Четыре дампа должны быть архивами PostgreSQL в формате `pg_dump -Fc`.
Из каталога `library-packages/sdku/1.0.0` вычислите SHA-256 каждого файла:

```powershell
Get-FileHash .\assets\model-clean.dump, .\assets\model-demo.dump,
             .\assets\ef-store-clean.dump, .\assets\ef-store-demo.dump |
    ForEach-Object { '{0}  {1}' -f $_.Hash.ToLowerInvariant(), $_.Path }
```

В `library.yml` смените `apiVersion`, допишите четыре пути к существующему
списку `files` и замените `user_scenarios.demo_project`. Подставьте
фактические хеши вместо значений в угловых скобках. Сохраните прочие поля
манифеста, в том числе `render` и `scripts`.

```yaml
apiVersion: platform.installer/application-package/v1alpha6
files:
  # Добавьте к существующему списку.
  - assets/model-clean.dump
  - assets/model-demo.dump
  - assets/ef-store-clean.dump
  - assets/ef-store-demo.dump
user_scenarios:
  demo_project:
    title: Демонстрационный проект
    description: Выбирает набор данных для двух новых БД и включает импорт XLSX.
    setting: demo_project_enabled
    actions:
      - kind: resource_initialization
        resource_ref: model
        restore_when_disabled:
          { source: assets/model-clean.dump, format: pg_custom, sha256: "<SHA256 model-clean.dump>" }
        restore_on_create:
          { source: assets/model-demo.dump, format: pg_custom, sha256: "<SHA256 model-demo.dump>" }
      - kind: resource_initialization
        resource_ref: ef-store
        restore_when_disabled:
          { source: assets/ef-store-clean.dump, format: pg_custom, sha256: "<SHA256 ef-store-clean.dump>" }
        restore_on_create:
          { source: assets/ef-store-demo.dump, format: pg_custom, sha256: "<SHA256 ef-store-demo.dump>" }
      - kind: package_script
        slot_ref: evo-scheduler
        script_ref: import-metadata
```

В экземпляре СДКУ настройте управляемые ресурсы `model` и `ef-store` с
привязкой `database`, как в [примере group_vars](configuration/group_vars.yml.example).
Удалите отдельные `restore_on_create` из параметров этих двух ресурсов, если
они уже заданы. Для демо разместите слот `evo-scheduler` и добавьте XLSX в
его пакет. Installer доставит его в `config/demo/demo_sdku.xlsx`.

После правок заново импортируйте изменённые пакеты. Если используете
`import-catalog.json`, обновите digest библиотеки `sdku` после добавления
дампов и digest пакета `evo-scheduler` после добавления XLSX. Сохраните проект
и выполните проверку с нужным состоянием галочки перед формированием плана.

| Галочка | Дампы при создании баз | Импорт XLSX |
| --- | --- | --- |
| Выключена | `model-clean.dump`, `ef-store-clean.dump` | Пропускается |
| Включена | `model-demo.dump`, `ef-store-demo.dump` | После готовности `evo-scheduler` |

Уже созданные базы не перезаписываются при переключении галочки.

## Дерево OPC UA для SDKU

Если выбран слот `opc-ua-server`, Installer доставляет `config/view.csv`
на каждый узел размещения и монтирует файл в `/usr/local/config/view.csv`.
При выключенном сценарии используется пустой файл из пакета. При включённом
сценарии используется включённый в пакет `assets/views/demo.csv`, подготовленный
из прилагаемой тестовой книги `demo_sdku.xlsx`. Если меняете книгу, пересоздайте
демофайл из того же XLSX, который импортируется в Scheduler. Из корня
`examples/sdku` выполните:

```powershell
.\tools\ConvertTo-OpcView.ps1 `
  -Workbook .\application-packages\evo-scheduler\1.0.0\assets\demo\demo_sdku.xlsx `
  -Output .\application-packages\opc-ua-server\1.0.0\assets\views\demo.csv -Prefix 'ak.demo' -Force
```

Имена узлов и папок OPC записываются строчными буквами, конечные `_`
удаляются из каждого сегмента. Например, объект `NPS1__NPS` с атрибутом
`.State.Rem` при префиксе `ak.demo` даёт путь `ak.demo.nps_nps1.state.rem`.
В шестом поле CSV сохраняется исходное имя сигнала СДКУ с его регистром.

**Обычная генерация использует только модель СДКУ.** Для своей книги достаточно
`./tools/ConvertTo-OpcView.ps1 -Workbook ./sdku.xlsx -Prefix ak.demo -Output ./view.csv`.
Лист `objects` задаёт идентификаторы и родителей, `objectTypes` — сигналы и типы значений.

| В модели СДКУ | В дереве OPC |
|---|---|
| Станция `NPS2_NPS___`, `RP1_RP___` | `nps_nps2`, `rp_rp1` |
| Задвижка `ZDV_<номер>` | `sw_<номер>`; `024-2` и `24` остаются разными номерами |
| Агрегат `MNA_<номер>`, контрольный пункт `KP_<км>` | `mna_<номер>`, `kp_<км>` |
| `ZDV.State.Status`, `ZDV.Remont.Status`, `ZDV.TI.Pin/Pout` | `status`, `remont.status`, `pin/pout` под своей задвижкой |
| `MNA.State.Off`, `MNA.Remont.Status` | `off`, `remont`; если в `Remont` есть другие поля, сохраняется группа `remont.status` |
| Станционные `TI.PconnIn/Out`, `TI.CountToCSPA`, `TR.CountFromCSPA` | `pconnin/pconnout`, `counttocspa`, `countfromcspa` |

У линейной задвижки номер берётся из имени самой задвижки, километр — из родительского КП.
Например, для `LU1_LU_10_ZDV_1.Remont.Status` на магистрали НПС1–РП1
получается `ak.demo.mn_nps1rp1.kp_10.sw_1.remont.status`.
Магистраль определяется по родителю `MT` либо по началу и концу однозначной
цепочки ЛУ в их подписях. При развилке или цикле без явного `MT` сохраняется
иерархия книги. Если километр в имени оборудования расходится с родительским
КП, генератор сохраняет указанного родителя и полный код оборудования и выдаёт предупреждение.

Для предварительного дерева из книги, содержащей только `objects`, добавьте
`-StandardSignals`. Тогда для ZDV, MNA, NPS, RP и LU используются встроенные
примеры типовых сигналов, а остальные классы представлены папками. Точный
состав переменных действующего объекта требует его `objectTypes`.

**Явное использование карты клиента.** Через `-AddressWorkbook` можно выбрать
книгу с листом `addressAttrs` (включая ту же книгу СДКУ). При таком запуске генератор
берёт полный путь из строкового NodeId в колонке E. Колонки A и B задают
объект и относительный атрибут. Например, `ns=2;s=AK.Demo.NPS_NPS1.SW_1.Status,0,1,1(2)`
даёт путь `ak.demo.nps_nps1.sw_1.status`. Настройки драйвера после запятой
в дерево не входят. `-Prefix` применяется только к путям, построенным по модели.

Если карта адресов находится в отдельной книге ЦСПА, передайте её через
`-AddressWorkbook`. Когда имя объекта в колонке A отличается от имени в
`objects.name` СДКУ, задайте пару `'имя в ЦСПА' = 'имя в СДКУ'` в `-ObjectMap`.
Например, для условной пары имён:

```powershell
.\tools\ConvertTo-OpcView.ps1 -Workbook .\sdku.xlsx -AddressWorkbook .\cspa.xlsx `
  -ObjectMap @{ 'NPS1_NPS__ZDV_1' = 'StationA_Valve01' } -Prefix 'ak.demo' -Output .\view.csv
```

Для строки с атрибутом `.State.StatusSrc` шестое поле в таком случае будет
`StationA_Valve01.State.StatusSrc`. Сигналы СДКУ без адреса получают путь
из модели. Генератор предупреждает об адресах без соответствующего сигнала СДКУ.
Если два разных сигнала получают один OPC-путь, генерация завершается ошибкой.

**Привязки ЦСПА по адресу сервера.** Если клиент и сервер используют разные
имена объектов или атрибутов, передайте табличный экспорт `addressAttrs`
(UTF-8, TAB, исходные семь заголовков). В этом режиме целевой объект и сигнал
определяет `reference`. Генератор записывает только адресованные узлы и рядом
создаёт `view.bindings.csv` с результатом для каждой строки.

```powershell
.\tools\ConvertTo-OpcView.ps1 -Workbook .\sdku.xlsx -CspaBindings .\addressAttrs.tsv `
  -CspaConnection OPCUA_CSPA -Prefix ak.demo -Output .\view.csv
```

| Путь под префиксом | Правило выбора объекта СДКУ |
|---|---|
| `nps_<имя>`, `rp_<имя>` | Станция нужного типа и имени из `objects`. КИП `pconnin/out` использует атрибут давления самой станции. |
| `<станция>.sw_<номер>`, `<станция>.mna_<номер>` | Дочерняя `ZDV` или `MNA` этой станции с точным номером, включая суффиксы. |
| `mn_<имя>.kp_<км>.sw_<номер>` | Задвижка под КП с указанным километром. Если пара КП и номера повторяется, проверяется точный объект клиента и его родитель. |
| `cspa.mn_<имя>.lu_<участок>.*` | ЛУ определяется по коду или паре конечных станций из подписи СДКУ. Для `mn_<имя>` без ЛУ нужен объект типа `MT`. Именованный технический объект в `internal` ищется отдельно. |
| `sou.lu_<участок>.*`, `skr.lu_<участок>.*` | Ищется объект подсистемы на этом ЛУ. Для `alarmleak` поддерживается и сигнал утечки соответствующей подсистемы непосредственно на ЛУ. |

Например, для задвижки `remont.status` соответствует `Remont.Status`,
а `status` соответствует `State.Status`. Тип значения берётся из
`objectTypes`. Если восстановлен только лист `objects`, можно добавить
`-ReferenceView .\reference-view.csv`: генератор подставит атрибуты и типы
из серверного примера для того же класса оборудования. Такие строки отмечаются
в отчёте как `reference type` и требуют сверки с целевой моделью.
При отсутствии объекта или однозначного атрибута строка остаётся в отчёте.
Выключенные привязки пропускаются. Одинаковый OPC-путь создаётся один раз.
Для клиента `Input` сервер выдаёт `Output`, для клиента `Output` — `Input`.
Строковый NodeId чувствителен к регистру: для подключения к дереву в нижнем
регистре в клиенте используйте `normalizedReference` из отчёта. Параметры
драйвера после запятой сохраняются.

После генерации обновите digest
изменённых пакетов в используемом каталоге импорта и переимпортируйте
пакеты `sdku` и `opc-ua-server` в проект. Для слота SDKU управляемый файл
используется вместо источника `mount-1`. Файл из `config_files` с
`destination: config/opcua.yml` монтируется в `/usr/local/config/opcua.yml`.
Если `mount-2` пуст, пакет формирует этот файл из `assets/config/opcua.yml.j2`.
OPC UA слушает `port-2.container` и объявляет `ansible_host` текущего размещения
(или имя узла из inventory при отсутствии адреса). `port-2.published` задаёт
внешний порт Docker. Если задан `mount-2`, используется указанный файл.
Для PKI укажите `mount-7`.

## Демоимпорт ЦСПА

Включите «Демонстрационный проект ЦСПА» в общих параметрах экземпляра
библиотеки и разместите слоты `evo-scheduler` и `cspa-impexp`. Для каждого
слота Core выбирает свой скрипт импорта. В фазе `after_ready` Installer
вызывает его один раз на первом по ID хосте размещения соответствующего слота.
При переименовании слота обновите `slot_ref` его действия в `user_scenarios.demo_project.actions`.

Исходные CSV положите в [assets/cspa-demo](library-packages/cspa/1.0.0/assets/cspa-demo)
библиотеки ЦСПА. В комплекте три минимальных словаря. Для рабочего
проекта добавьте остальные CSV из своего экспорта, включая определения
типов, которых ещё нет в `default_project`. После замены
CSV пересчитайте digest библиотеки и импортируйте её в проект. Для перехода
с прежнего примера обновите также пакет scheduler и runtime с поддержкой v1alpha7.

В [types.json](library-packages/cspa/1.0.0/assets/cspa-demo/types.json) каждая запись
задаёт значение колонки `type` и точный префикс имени и метки, включая разделитель.
Без `slots` правило действует на все выбранные слоты библиотеки. Пример для
двух типов, второй из которых нужен только для переименованного слота scheduler:

```json
[
  {"type": "_tnCSPA_AlgDiag", "prefix": "_tnCSPA_AlgDiag_"},
  {"type": "_tnCSPA_ConsensusDiag", "prefix": "_cons_", "slots": ["scheduler-main"]}
]
```

- Формат словарей — UTF-8, разделитель `;`, между заголовком и данными
  пустая строка той же ширины. Имена CSV соответствуют именам словарей API.
- Для каждого размещения выбранного приложения `objects.csv` получает
  имя из префикса `_tnCSPA_AlgDiag_` и имени контейнера с заменой дефисов
  на подчёркивания. Например, `alarm-service-cspa-app1` даёт
  `_tnCSPA_AlgDiag_alarm_service_cspa_app1`; в `label` входят слот и хост.
- В `routeAttrs.csv` ссылка `object` совпадает с именем объекта. Маршрут
  получает `parameter=.`, `descentRule=rcv` и фактический Kafka-топик
  роли `main` выбранной библиотеки. Если исходный файл содержит `active`,
  новые строки получают `true`. В JAR scheduler `078b0422-redos` у
  `RouteDto` четыре поля; загрузчик игнорирует `active` с диагностикой
  `MISSING_COLUMN`. Стартовый CSV содержит четыре поддерживаемые колонки.
- В копии `routeAttrs.csv` внутри ZIP каждый существующий маршрут получает
  фактический топик `main`, в том числе когда в `topic` пусто или указан
  другой топик. Остальные ячейки, порядок строк и форматирование сохраняются.
  Недостающие маршруты добавляются в конец по ключу `object` и `parameter`.
  В `objects.csv` и `topics.csv` добавляются только недостающие записи по
  ключу `name`. Все словари лежат в корне ZIP. Исходные файлы остаются без изменений.
- Скрипт отправляет multipart `file` и `request={"project":"default_project"}`
  на `POST /task/with-upload/IMPORT_METADATA`, затем проверяет
  `GET /info/{id}`. Повторный Apply с включённой галочкой создаёт новое
  задание из исходных CSV. Scheduler передаёт записи в Data Manager через upsert.

Проверка с тестовыми CSV и HTTP-сервером на РЕД ОС:
`python3 examples/sdku/qa/test_cspa_demo.py -v`.

### Загрузка XLSX в impexp

Сценарий уже привязан к слоту `cspa-impexp`. При включённом демо
и размещении обоих слотов Core назначает отдельный однократный импорт
для каждого приложения. После статуса `healthy` контейнера impexp
скрипт отправляет одну книгу в поле `file`: сначала `POST /cspa-config`,
затем после ответа 2xx — `PUT /tag-value/file`. При выключенном демо запросов нет.

Перед установкой замените заглушки:

- В `application-packages/cspa-impexp/1.0.0/roles/application_cspa-impexp/defaults/main.yml` укажите рабочий образ и команду запуска. Проверьте порты (в примере `127.0.0.1:18080 → 8080`) и путь готовности `IMPEXP_READY_PATH` (в примере `/ready`). Проверка внутри контейнера использует `curl` и его внутренний HTTP-порт. Скрипт на хосте использует опубликованный порт своего размещения через `IMPEXP_URL`.
- Замените тестовую книгу `library-packages/cspa/1.0.0/assets/impexp/demo_cspa_meta.xlsx` книгой, которую принимает ваш impexp. В поставляемом XLSX только лист с пояснением.

Пересчитайте digest изменённых пакетов, импортируйте их и выберите оба слота в проекте. Повторный запуск импорта начинается с POST, в том числе после ошибки PUT.

## Перед будущим запуском

- Для `ham-backend`, `hmi-frontend-viewer-noszi`, `iec60870` точная
  команда указанной версии образа не найдена. Указать **argv-массив** в
  `overrides.command` после проверки именно этого образа. Заглушка намеренно
  требует `sdku_start_commands`, без выдуманной команды и автоматического pull.
- Настроить ENV: внешние URL, темы и адреса приложений.
  Неизвестные одиночные ENV оставлены пустыми; это не готовые подключения.
  Повторно используемые обязательные параметры сохраняют проверки в выражениях.
- Заполнить `parameters.mount_sources` для файлов/данных. Для frontend нужны
  корректные существующие TLS-файлы; приватные ключи с источника не переносились.
- Выбрать bindings `database`, `analytics`, `cache`, `messaging`, `secrets` и
  `application-pki`. Создание БД/прав не выводится автоматически из ENV:
  ресурсы и accounts надо объявить через существующие формы/vars, либо явно
  выбрать существующие credentials.
- Проверить TLS-профили приложений: исходный base имел SSL=false, JKS/cacerts,
  а Core материализует PKCS12. Пути адаптированы к Core; поддержку формата и
  правильные SSL/type параметры конкретных образов ещё предстоит подтвердить.
  Выбор Kafka CLIENT_SSL в bindings сам по себе не меняет эти параметры.
- Проверить Redis connection type/Sentinel, ClickHouse HTTPS и клиентские URL,
  доступность Schema Registry, внешние приложения, порты и права пользователя
  контейнера на runtime PKI/Agent файлы.
- Образы не скачаны и не упакованы в offline bundle. Реальные UI Import/Save,
  Project Verify всего проекта, Compose render на целевом runtime и запуск
  приложений в текущей работе не подтверждались.

Подробности структурной проверки: [validation.md](validation.md).

Shared Kafka/Redis/Registry addresses are rendered once into the library base
Compose from Core-resolved bindings. Registry lists all enabled HTTPS targets.
Application Compose retains only own ENV and explicit differences. Generated ENV
keys and values use double quotes. Compose preserves the original image name;
its delivered and running image IDs remain locked and verified.

Existing generated `SERVER_ID` is passed from `.env` through base-compose.
Kafka client IDs include the application instance and `SERVER_ID`; alarm-service
static `group.instance.id` also includes `SERVER_ID`. Consumer `group.id` and
Streams `application.id` remain shared by replicas of the same application.
`tn-scada.kafka.listener.store-id` uses `SERVER_ID` to separate manually assigned
compact loaders from the main consumer group; their offset commits must not
reuse the active subscription group's membership.
HTTP container healthchecks use `curl --fail`, so an HTTP503 response cannot
pass merely because one component in its JSON body has status UP.

Library runtime_directory can be overridden in group_vars; by default it is
~/<library instance ID> under the target Docker account. Empty resets to package
default. Existing directories are not moved or removed automatically.

Evo user inputs use the application's «Файлы» / `config_files` list. Source paths
are relative to the package allowlist; destination `imitator/lib/user.jar`, for
example, is delivered under the instance's `config/` and mounted read-only at
`/usr/local/app/imitator/lib/user.jar`. No manually prepared host directories are
required. Set the matching main class and source/JAR paths for the chosen inputs.
The QA-only `qa/evo-manager/src/qa/sdku/StartupMock.java` logs
`SDKU_EVO_MOCK_STARTED` through `main(Evo)` without accessing tags or Kafka data.
It does not replace the original Evo image or production scripts.

Kafka, PostgreSQL and ClickHouse names are selected by direct logical resource keys.
Library resource_defaults.kafka.topics holds main/main_compact/alarms/alarms_compact;
resource_defaults.postgresql.databases holds model (tn-scada), alarms_db
(tn-scada-alarms), preferences (user-preferences) and ef-store (ef-store).
Select each required ID and provider under resources. Defaults alone create nothing.
Resource IDs are unique across types; alarms_db avoids collision with Kafka alarms.

ENV uses {{ application_topics.kafka.main.name }} and
{{ application_databases.postgres.model.name }}; ef-backend uses
{{ application_databases.postgres['ef-store'].name }}. Account databaseRef uses
the same resource ID. A CSPA library can supply different physical names without
changing application packages. No topicBindings map is needed in SDKU.

To change sdku-main to sdku-main-2, override resources.main.parameters.name
(or resource_defaults.kafka.topics.main.name). To select a different logical ID
for one application, edit that application's ENV template to reference that key.
Clear a resource name override in Resources to restore defaults; RF/minISR still
follow the actual Kafka deployment.

Migration is explicit: import updated packages with the matching runtime, select
required resources, update account databaseRef overrides, and remove obsolete
SDKU topicBindings from group_vars. Legacy explicit bindings remain supported and
win on colliding keys, so leaving an old map changes direct-key behavior.
Remove obsolete database_name and topic parameter overrides when replacing their
ENV consumers with resource references. Preserve provider/account/secret settings. Remove explicit
JDBC/topic ENV overrides only where direct defaults should take effect. Save,
Verify, then build a fresh plan. Working projects are never rewritten or deployed
automatically. Legacy topic selection controls appear only for declared or
authored bindings.

For already managed resources, preserve installed resource IDs/ownership markers.
Keep their existing keys and set JDBC/topic ENV templates and account databaseRef
overrides to those keys when adopting updated packages. Renaming a selected key
is not an ownership migration; do not keep two IDs for the same physical object.

### Library-owned connection declarations and ClickHouse history

Applications may select a unique list of library connection keys, e.g.
connections: [clickhouse, kafka, redis, vault]. Library connections remains a map
of full library_binding/protocol/purpose declarations. Old application declaration
maps remain supported. Standard Ansible tasks validate keys and resolve one map
before resource contexts and parameters/ENV; providers and accounts reuse it.
Accounts, usernames, privileges and ENV remain application-owned. No per-app
connection inference from credentials/ENV or independent UI/Go resolver is added.

resource_defaults.clickhouse.databases.history.name defaults to
{{ library_instance_id | replace('-', '_') }}. It is resolved on the Execution
Node after binding the current library identity. Library instance resource_defaults
in group_vars overrides the package; selected resource.parameters overrides both.
Defaults alone create nothing. ClickHouse JDBC and account databaseRef use history,
ENV reads application_databases.clickhouse.history.name. The same normalized DB
name feeds provider jobs; existing table templates, grants and standalone/cluster
engine selection are unchanged. Tables are created for selected ClickHouse DBs.

Resources supports selecting history from defaults, explicit name/clear-reset and
fresh-only Core name display. UI never evaluates the default expression. Existing
installed resource IDs/ownership must be preserved via account/ENV/name overrides;
key changes do not migrate/adopt installed objects. No automatic project migration.

The history database resource key differs from connection key clickhouse and
provider binding analytics. Library instance sdku-main defaults to DB sdku_main;
override resource_defaults.clickhouse.databases.history.name or
resources.history.parameters.name in group_vars when an existing/custom DB name
must be kept. Remove obsolete ClickHouse database_name overrides when replacing
the corresponding JDBC ENV with the resource reference. Preserve existing users,
grants, secrets and installed resource markers.


Redis metadata names are library resources: dm-meta, alert-hdl and alert-class.
Select each as redis.key on cache; defaults derive physical names from library_instance_id.
Shared ENV reads library_resources; application-owned key/channel grants can use
the same names. These selections never create empty Redis data.
