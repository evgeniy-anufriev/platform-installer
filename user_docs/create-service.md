# Добавление нового инфраструктурного сервиса

Инфраструктурный сервис — устанавливаемая и проверяемая средствами Ansible служба, например Chrony, PostgreSQL или Redis. **Тип сервиса** определяет доступные режимы, параметры, роли участников и способ установки. **Экземпляр сервиса** выбирает один из этих режимов и связывает тип с конкретными серверами проекта. Один тип может использоваться в нескольких проектах.

Для добавления собственного типа требуются исходный код Platform Installer, Ansible-коллекция сервиса и выпуск обновлённого комплекта исполнения (runtime bundle). Из этого комплекта Installer читает рабочий каталог сервисов, а узел исполнения получает playbook-файлы. После привязки комплекта к проекту новый тип становится доступен для размещения в «Топологии». Для добавления ещё одного экземпляра уже поставляемого типа достаточно начать с [настройки проекта](#7-создание-экземпляра-в-проекте).

Начать с генератора можно по [пошаговому примеру Prometheus с TLS и точкой входа через HAProxy](#8-как-добавить-prometheus-с-tls-и-endpoint-через-haproxy). Ниже на примере Chrony разобраны устройство пакета и ручная регистрация.

## 1. Определение режима работы

До создания файлов следует определить, что именно будет устанавливать и проверять роль.

| Решение | Как используется |
|---|---|
| Идентификатор типа | Одно постоянное имя в каталоге `services/<тип>/`, в `metadata.id`, реестре исполнения и поле проекта `serviceType`. |
| Режимы и участники | Для каждого режима указываются допустимые роли узлов, минимальное и при необходимости максимальное число участников. Это определяет варианты размещения в Installer. |
| Настраиваемые значения | Общий параметр экземпляра относится к области `deployment`, индивидуальный параметр участника — к `member`. Для каждого значения требуется связь с переменной роли. |
| Программное обеспечение | Перечень пакетов и файлов, поддерживаемая ОС и архитектура, доступный источник установки. |
| Критерий готовности | Наблюдаемый признак работы установленной службы, который можно проверить повторно без изменения сервера. |

В качестве образца далее используется существующий пакет Chrony. Его тип — `chrony`, режим — `ntp`, роли участника — `server` и `client`. Серверу задаются разрешённые сети, клиенту — адрес источника времени. Результат работы клиента проверяется по синхронизации с заданным источником. [Каталог пакета Chrony](../services/chrony)

## 2. Создание файлов пакета

Исходный каталог сервиса имеет путь `services/<тип>/`. Версия указывается в манифесте. Обозначение `<коллекция>` в схеме ниже — имя Ansible-коллекции, `<роль>` — имя роли внутри неё. Полное имя роли образуется как `platform.<коллекция>.<роль>`.

```text
services/<тип>/
├── service.yml
├── compatibility.yml
├── configuration.schema.json          # результат генерации
├── artifacts.yml                      # при ссылках на артефакты
├── README.md
├── examples/inventory.yml
├── playbooks/
│   ├── apply.yml
│   └── verify.yml
└── ansible_collections/platform/<коллекция>/
    ├── galaxy.yml
    ├── README.md
    └── roles/<роль>/
        ├── defaults/main.yml
        ├── tasks/main.yml
        ├── tasks/preflight.yml
        ├── tasks/verify.yml
        ├── handlers/main.yml           # если нужны обработчики
        └── templates/                  # если службе нужны файлы конфигурации
```

| Файл | Чем заполнить |
|---|---|
| `service.yml` | Описание типа, режимов, настроек, точек входа и требований к ПО. Это источник для каталога и формы настройки. |
| `compatibility.yml` | Идентификатор сервиса и сочетания ОС, версии, архитектуры, источника и статуса совместимости. Статус `candidate` означает, что сочетание заявлено как кандидат. [Пример файла](../services/chrony/compatibility.yml) |
| `artifacts.yml` | Метаданные файлов поставки, на которые ссылается `artifacts[].artifactRef` в манифесте. Для сервиса с пустым `artifacts: []` и системным пакетом требования к пакету можно описать в `runtimeRequirements`. [Пример поставки с артефактами](../services/kafka/artifacts.yml) |
| `galaxy.yml` | Метаданные коллекции Ansible: пространство имён, имя, версия, README и авторы. [Пример метаданных](../services/chrony/ansible_collections/platform/chrony/galaxy.yml) |
| `defaults/main.yml` | Исходные значения переменных роли и пустой список участников, если роль ожидает список. Имена должны совпадать с `roleVariable` и `x-memberListVariable` в манифесте. |
| `tasks/`, `templates/`, `handlers/` | Проверки до изменений, установка, конфигурация, запуск службы, обработка изменений и проверка результата. Имена вспомогательных файлов выбирает автор роли. |
| `playbooks/apply.yml` и `playbooks/verify.yml` | Две точки запуска контроллера Installer. Первая применяет конфигурацию, вторая проверяет фактическое состояние. |
| `examples/inventory.yml`, `README.md` | Минимальное ручное размещение, назначение переменных, условия запуска и ожидаемый результат проверки. |

## 3. Описание типа в service.yml

Ниже приведён манифест по образцу Chrony с одним настраиваемым параметром. Для нового сервиса необходимо заменить идентификатор, версию, режимы, поля и FQCN роли на значения своей реализации. Полный исходный манифест Chrony содержит также параметр разрешённых сетей сервера. [Манифест Chrony](../services/chrony/service.yml) · [Схема ServiceManifest v1alpha2](../contracts/service-manifest/v1alpha2/schema.json)

```yaml
apiVersion: platform.installer/service-manifest/v1alpha2
kind: ServiceManifest
metadata:
  id: chrony
  version: "1.0.0-alpha.1"
  displayName: Chrony
  description: Локальный NTP-сервер и клиенты Chrony
  category: network
modes:
  ntp:
    displayName: NTP
    memberRoles: [server, client]
    placement: {explicit: true, minMembers: 1, distinctHosts: true}
capabilities: [service.chrony.ntp]
dependencies: []
configurationSchema: {$ref: configuration.schema.json}
configuration:
  additionalProperties: false
  settings:
    ntpServer:
      kind: MANAGED
      roleVariable: platform_chrony_ntp_server
      type: string
      scopes: [member]
      validation: {minLength: 1, maxLength: 253}
      ui: {label: NTP-сервер, description: Адрес источника времени для клиента., section: NTP, order: 10}
roleEntrypoints:
  apply: {fqcn: platform.chrony.chrony, variablesPrefix: platform_chrony_, x-memberListVariable: platform_chrony_instances}
  verify: {fqcn: platform.chrony.chrony, variablesPrefix: platform_chrony_, x-memberListVariable: platform_chrony_instances}
artifacts: []
runtimeRequirements:
  - {id: chrony, name: chrony, version: "", os: redos, architecture: x86_64, requiredOffline: false}
compatibilityRef: compatibility.yml
```

**Размещение.** Каждый ключ `modes` — значение, которое затем записывается в `serviceDeployments.<экземпляр>.mode`. В `placement` обязательны `explicit: true` и `minMembers`. Для ограничения числа участников предусмотрено `maxMembers`. Поле `distinctHosts` требует разнести участников по разным хостам. Для ограничения количества участников отдельной роли предусмотрено `roleCardinality`. Режим `hostScoped` подходит службам, для которых участником является сам сервер.

**Параметры.** Ключ `configuration.settings.ntpServer` — имя поля в проекте. Значение `roleVariable: platform_chrony_ntp_server` — имя входной переменной Ansible. В `validation` задаются ограничения, в `ui` — название, пояснение, раздел и порядок показа. Логика службы реализуется в роли. В примере адрес проверяется для роли `client`, а затем используется в шаблоне конфигурации. [Проверка параметров Chrony](../services/chrony/ansible_collections/platform/chrony/roles/chrony/tasks/preflight.yml) · [Шаблон конфигурации](../services/chrony/ansible_collections/platform/chrony/roles/chrony/templates/chrony.conf.j2)

**Интеграции.** Если сервис открывает сетевой порт, его описание размещается в `listeners`. Назначение, протокол, порт и поддержка TLS определяются самим сервисом. Возможности, предоставляемые другим компонентам, объявляются в `capabilities`, требуемые возможности — в `dependencies`. Если требуется новый способ разрешения адресов, выдачи учётных данных или создания ресурсов, соответствующую обработку необходимо реализовать и проверить в Core. Одно новое имя в `capabilities` такой обработки не добавляет. [Пример описания слушателей и возможностей Redis](../services/redis/service.yml)

## 4. Реализация установки и проверки

1. В `defaults/main.yml` задать документированные значения переменных. Для Chrony список размещений — `platform_chrony_instances`, адрес NTP-сервера — `platform_chrony_ntp_server`. Роль должна работать как с переменными из ручного inventory, так и с рассчитанными Core значениями. [Defaults роли](../services/chrony/ansible_collections/platform/chrony/roles/chrony/defaults/main.yml)
2. В начале обоих playbook-файлов загрузить `platform.core.runtime_role_variables`, когда передана переменная `platform_execution_role_variables_by_host`. После этого вызвать роль сервиса. В простом случае достаточно одного play на группе `platform_targets`. Если порядок зависит от ролей участников, разделить применение на этапы. Chrony сначала проверяет все размещения, затем устанавливает серверы и только потом клиентов. [Playbook Apply](../services/chrony/playbooks/apply.yml) · [Playbook Verify](../services/chrony/playbooks/verify.yml)
3. До первого изменения проверить входные параметры, размещение, наличие конфликтующих служб, допустимость изменения существующей конфигурации и выбранный источник установки. При выполнении через Installer роль использует решение Core по каждому узлу. Совместимый пакет из настроенного разрешённого репозитория имеет приоритет, далее используется совместимый артефакт проверенного офлайн-комплекта. При отсутствии обоих источников установка блокируется. В Chrony эти этапы используют `platform.core.artifact_source_gate` и `platform.core.artifact_delivery`. [Проверка перед установкой](../services/chrony/ansible_collections/platform/chrony/roles/chrony/tasks/preflight.yml) · [Задачи установки](../services/chrony/ansible_collections/platform/chrony/roles/chrony/tasks/main.yml)
4. Реализовать повторяемое применение. Пакет устанавливается при отсутствии, шаблон записывается при изменении содержимого, обработчик перезапуска вызывается при изменении конфигурации. Для службы со встроенным валидатором шаблон проверяется перед заменой рабочего файла. Пароли и закрытые ключи передаются через штатные механизмы времени выполнения.
5. В `tasks/verify.yml` проверить состояние, значимое для работы сервиса. Для клиентской роли Chrony это активная служба плюс синхронизация именно с выбранным NTP-источником. Проверка должна сообщать о расхождении и оставлять сервер без изменений. [Задачи проверки Chrony](../services/chrony/ansible_collections/platform/chrony/roles/chrony/tasks/verify.yml)

Ниже показана точка входа Verify. Для собственного сервиса меняются полное имя роли и вызываемый файл задач.

```yaml
- name: Проверка сервиса
  hosts: platform_targets
  become: true
  gather_facts: false
  tasks:
    - name: Загрузить рассчитанные переменные текущего узла
      ansible.builtin.include_role:
        name: platform.core.runtime_role_variables
      when: platform_execution_role_variables_by_host is defined

    - name: Проверить службу и результат её работы
      ansible.builtin.include_role:
        name: platform.chrony.chrony
        tasks_from: verify.yml
```

## 5. Регистрация и генерация файлов

[Генератор сервиса](../ansible-core/tools/import_platform_service.py) создаёт схему и назначает приоритет в Installer. Если пакет создан вручную, его можно [импортировать целиком](../docs/guides/import-platform-service.md#импорт-готовых-плейбуков-или-пакета) или выполнить эти действия самостоятельно.

| Расположение | Необходимое действие |
|---|---|
| [Генератор схем конфигурации](../ansible-core/tools/build_service_configuration_schema.py) | Генератор автоматически находит `services/*/service.yml`. Создать `services/<тип>/configuration.schema.json` из настроек манифеста командами ниже. |
| [Контроллер исполнения](../ansible-core/tools/execution_controller.py) | Изменения не требуются. Для любого типа сервиса из рабочего комплекта контроллер запускает `services/<тип>/playbooks/apply.yml` или `verify.yml` в соответствии с утверждённым планом. |
| [Конфигурация Installer](../config/application.yml) | Добавить одну запись вида `{serviceType: chrony, priority: 0}` в `serviceExecutionPriorities`, подставив новый тип и требуемый неотрицательный приоритет. Запись должна быть уникальна по типу. Несколько разных типов могут иметь одинаковое число. |
| [Сборщик рабочего комплекта](../ansible-core/tools/build_execution_runtime_bundle.py) | При сборке рабочий каталог формируется автоматически из `services/*/service.yml`. В него попадут файлы нового пакета. Каталог примеров генерируется отдельно. |

Команды выполняются из корня актуального дерева исходников на узле исполнения с подготовленной средой Core. Значение `SERVICE_ID` должно совпадать с именем каталога сервиса. Первая команда нужна после изменения описания параметров в `service.yml`. Вторая только проверяет схему.

```sh
SERVICE_ID=chrony
python3 ansible-core/tools/build_service_configuration_schema.py --service "$SERVICE_ID"
python3 ansible-core/tools/build_service_configuration_schema.py --service "$SERVICE_ID" --check
```

Installer читает рабочий каталог из привязанного комплекта. [Обновление тестового каталога и примеров](../docs/guides/import-platform-service.md#обновление-тестового-каталога-и-примеров) включается отдельно флагом `--update-fixtures`.

## 6. Проверка роли и выпуск комплекта

Сначала проверяются оба playbook-файла с ручным inventory. Указанный в примере путь коллекции сервиса — каталог, **содержащий** `ansible_collections/`. Перед запуском Apply в рабочей копии inventory должны быть заданы адреса выделенных тестовых серверов, роли участников и параметры службы.

```sh
SERVICE_ID=chrony
export ANSIBLE_CONFIG="$PWD/ansible-core/ansible.cfg"
export ANSIBLE_COLLECTIONS_PATH="$PWD/ansible-core/collections:$PWD/services/$SERVICE_ID"
cp "services/$SERVICE_ID/examples/inventory.yml" ./inventory-test.yml
# Заменить демонстрационные адреса и значения в inventory-test.yml.
ansible-playbook -i inventory-test.yml "services/$SERVICE_ID/playbooks/apply.yml" --syntax-check
ansible-playbook -i inventory-test.yml "services/$SERVICE_ID/playbooks/verify.yml" --syntax-check
```

На тестовых серверах выполнить тот же Apply без `--syntax-check`, затем Verify. Повторный Apply с теми же входами должен сохранять установленную конфигурацию. Отдельно проверяются отклонение недопустимой настройки перед изменениями и обнаружение отклонения состояния при Verify. Для установки из офлайн-комплекта проверка должна охватывать доставку требуемых файлов на целевую ОС и архитектуру.

Для передачи сервиса в Installer требуется новый комплект. Команда ниже выполняется в доверенной среде сборки на Linux. `RUNTIME_INPUT` — подготовленный каталог зависимостей, `BUNDLE_OUTPUT` — новый выходной каталог, `BUNDLE_VERSION` — версия выпуска. Значение `--platform` соответствует тестируемой платформе.

```sh
python3 ansible-core/tools/build_execution_runtime_bundle.py \
  --runtime-input "$RUNTIME_INPUT" --output "$BUNDLE_OUTPUT" \
  --bundle-version "$BUNDLE_VERSION" --platform redos:8.0:x86_64
platform-installer -command validate-bundle -bundle "$BUNDLE_OUTPUT"
```

В собранном комплекте должны присутствовать запись нового типа в `catalog/service-catalog.yml`, его коллекция и оба playbook-файла. На рабочей станции опубликовать проверенный комплект штатным способом и привязать проект к его контрольной сумме. Для существующего проекта доступен поток привязки через Installer. При отдельной публикации через CLI используется `platform-installer -command publish-bundle -bundle <каталог> -cache <активный-кэш>`. Публикация заменяет активный комплект. Если нужен предыдущий выпуск, его следует предварительно сохранить. После привязки подготовить узел исполнения до статуса `READY` для выбранного комплекта. [Порядок публикации и привязки](../docs/agent-procedures/runtime-bundle.md)

## 7. Создание экземпляра в проекте

1. Открыть «Топологию» проекта с новым комплектом. Добавить экземпляр сервиса, указать его идентификатор, тип и режим из манифеста.
2. Назначить участников на серверы и выбрать их роли. В «Сервисах» задать значения общих параметров и параметры отдельных участников в соответствии с их областью действия.
3. Сохранить проект и выполнить Project Verify. Затем построить свежий план для сохранённой версии и проверить операции Apply и Verify, выбранные узлы и источники артефактов. После подтверждения плана выполнить установку. Для приёмки через Installer требуется успешное завершение обеих операций при запуске через реальный интерфейс.

В YAML тип и имя экземпляра задаются раздельно. Следующие фрагменты показывают размещение клиента Chrony в существующем проекте. Раздел из первого фрагмента дополняет `group_vars`, раздел из второго — `host_vars` конкретного сервера. Внешний NTP-сервер должен быть доступен с этого узла.

```yaml
platform_desired_state:
  serviceDeployments:
    time-main:
      serviceType: chrony
      mode: ntp
      configuration: {}
```

```yaml
platform_deployments:
  time-main:
    members:
      time-client-1:
        roles: [client]
        configuration:
          ntpServer: ntp.example.org
```

Здесь `time-main` связывает определение экземпляра с размещением, `time-client-1` обозначает участника, а `ntpServer` соответствует полю из манифеста. Core передаёт его значение роли в `platform_chrony_ntp_server`. В результате один параметр используется для настройки клиента и для проверки того, с каким сервером он синхронизирован.

## 8. Как добавить Prometheus с TLS и endpoint через HAProxy

Здесь создаётся **тип сервиса** `prometheus`. Затем в проект добавляется **экземпляр** `monitoring`. Его точка входа (endpoint) — общий адрес, по которому клиенты обращаются к Prometheus через HAProxy.

```text
Клиент → https://monitoring.ops.example.org:443 → VIP группы ops
       → HAProxy → HTTPS на порту 9090 одного из узлов Prometheus
```

В примере используются три сервера. На `node1` и `node2` размещены Keepalived и HAProxy одной группы. Для первого запуска на тех же двух узлах размещаем `monitoring`. Каждый процесс Prometheus опрашивает цели самостоятельно и хранит свои данные. HAProxy распределяет запросы, синхронизации хранилищ между процессами нет. Вариант с Prometheus только на `node3` разобран в конце раздела.

### Шаг 1. Создать каркас

Команды выполняются из корня исходников на узле разработки РЕД ОС с подготовленной средой Core. Нужен доступный для целевой ОС пакет `golang-github-prometheus`. Пример рассчитан на чистые узлы с поддержкой `LoadCredential` в systemd. Проверьте, что RPM предоставляет `prometheus.service`, `/usr/bin/prometheus`, `/usr/bin/promtool` и каталог `/etc/prometheus`. Служба должна работать от пользователя `prometheus` с группой `prometheus`.

**Если в исходниках уже есть [services/prometheus](../services/prometheus/service.yml)**, генератор защитит его от перезаписи. Для упражнения с HTTPS возьмите отдельную рабочую копию с генератором, в которой ещё нет этого пакета. Не удаляйте существующую роль. Для размещения готового типа без изменения протокола переходите к [созданию экземпляра](#7-создание-экземпляра-в-проекте).

В готовом пакете Prometheus по умолчанию слушает HTTP на порту 9090. Его [Apply](../services/prometheus/playbooks/apply.yml) подключает хук публикации, а [Verify](../services/prometheus/playbooks/verify.yml) проверяет Prometheus, цели опроса и провайдеров. Ниже создаётся вариант с HTTPS.

```bash
python3 ansible-core/tools/import_platform_service.py --id prometheus \
  --rpm golang-github-prometheus --port 9090 --tls --haproxy --data-directory
```

Здесь `--port` задаёт порт самого Prometheus. Внешний порт 443 задаёт HAProxy. Опция `--tls` подключает получение сертификата и ключа, а `--haproxy` добавляет поддержку endpoint и вызовы общего хука. Группа точек входа выбирается позже в проекте.

| Что проверить после запуска | Ожидаемый результат |
|---|---|
| `services/prometheus/service.yml` | Режим `standalone`, слушатель HTTPS, `endpoint: {}`, `x-haproxyBackendDefaults` с `ssl: true` и `sslVerify: required`, требование к RPM в `runtimeRequirements` |
| `services/prometheus/playbooks/apply.yml` | Проверка размещения, установка RPM, подготовка PKI, выбор сертификата, вызов роли и публикация endpoint |
| `services/prometheus/playbooks/verify.yml` | Выбор плана PKI, вызов проверки роли и хука endpoint с `platform_endpoint_verify_only: true` |
| `config/application.yml` | Идентификатор `prometheus` появился в `serviceExecutionPriorities` |

Дальше все пути к задачам и шаблонам указаны относительно `services/prometheus/ansible_collections/platform/prometheus/roles/prometheus/`. В созданном `defaults/main.yml` уже есть три переменные.

```yaml
platform_prometheus_port: 9090
platform_prometheus_tls_profile: ''
platform_prometheus_data_root: "{{ platform_data_root_directory | default('/var/lib') | regex_replace('/+$', '') }}/{{ platform_execution_service_deployment }}"
```

Опция `--data-directory` регистрирует настройку `dataRoot`. При общем каталоге `platform_data_root_directory: /data/platform` экземпляр `monitoring` получает каталог `/data/platform/monitoring` на каждом узле. Если в «Сервисах» указать для него «Каталог данных» `/mnt/ssd/metrics`, роль использует этот путь целиком. Существующая история автоматически не переносится. До смены пути остановите запись и отдельно перенесите данные, если требуются прежние метрики.

Значение TLS-профиля поступит из проекта. В исходниках роли не требуется хранить сертификаты или ключи.

### Шаг 2. Выбрать один способ установки RPM

**С `--rpm`** переходите к шагу 3. Сгенерированный Apply уже вызывает `platform.core.install_service_rpms` до подготовки PKI. Не дублируйте установку в `tasks/main.yml`.

**Без `--rpm`** на шаге 1 вместо основной команды выполните `python3 ansible-core/tools/import_platform_service.py --id prometheus --port 9090 --tls --haproxy --data-directory`. Генератор оставит `runtimeRequirements: []`. Если пакет нужен, замените эту строку в `services/prometheus/service.yml` следующим блоком.

```yaml
runtimeRequirements:
  - id: prometheus
    name: golang-github-prometheus
    version: ""
    os: redos
    architecture: x86_64
    requiredOffline: false
```

В начало `tasks/main.yml` перед настройкой Prometheus добавьте задачу с теми же `id` и `name`. Если установка должна предшествовать PKI, выбирайте вариант с `--rpm` на шаге 1.

```yaml
- name: Установить Prometheus из выбранного Core источника
  ansible.builtin.include_role:
    name: platform.core.install_service_rpms
  vars:
    platform_service_rpms:
      - {id: prometheus, name: golang-github-prometheus}
```

Оба варианта используют источники конкретного узла. Сначала проверяется совместимый пакет в разрешённом репозитории, затем в комплекте. Отсутствие пакета в обоих источниках блокирует установку. Генератор не скачивает RPM.

### Шаг 3. Настроить сбор метрик и HTTPS

Создайте каталог `templates/` рядом с `tasks/`. В `templates/prometheus.yml.j2` задайте цели опроса. Пример предполагает, что `node-exporter` уже работает на всех трёх серверах, а `cadvisor` — на узлах с контейнерами. Это самостоятельные сервисы. Команда из шага 1 их не устанавливает.

```jinja2
global:
  scrape_interval: 15s
{% set jobs = [] %}
{% for id, service in (platform_resolved_services | mandatory) | dictsort %}
{% if 'service.metrics.prometheus' in service.capabilities and service.hosts %}
{% set port = service.configuration.port | mandatory('Missing resolved metrics port for ' ~ id) %}
{% if port is not integer or port < 1 or port > 65535 %}
{{ undef('Invalid metrics port for ' ~ id) | mandatory }}
{% endif %}
{% set targets = [] %}
{% for host, node in service.hosts | dictsort %}
{% set address = '[' ~ node.address ~ ']' if ':' in node.address else node.address %}
{% set _ = targets.append(address ~ ':' ~ port) %}
{% endfor %}
{% set _ = jobs.append({'job_name': id, 'static_configs': [{'targets': targets}]}) %}
{% endif %}
{% endfor %}
scrape_configs: {{ jobs | to_json }}
```

Prometheus выбирает все размещённые экземпляры, у которых в `service.yml` объявлена возможность `service.metrics.prometheus`. Каждый такой сервис должен отдавать метрики по HTTP на `/metrics` и иметь целочисленный параметр `port` на уровне экземпляра. Для каждого ID шаблон создаёт отдельную группу целей `job_name`. Если порт не разрешён, формирование конфигурации завершится ошибкой.

Installer передаёт переменную `platform_resolved_services` в Apply и Verify. В ней доступны ID экземпляра, тип, режим, возможности, адреса узлов, участники, разрешённые открытые параметры и FQDN при наличии. Полный перечень полей приведён в [описании Core](../docs/ansible-core.md#shared-service-projection).

**Прямой запуск Ansible.** Подготовка `resolved-services.json` не требуется. Общий плейбук `check-service-placement.yml` один раз вычисляет `platform_resolved_services` по полному inventory и каталогу. Поэтому Prometheus на `node3` получает адреса экспортёров на `node1` и `node2`, даже если они не входят в `--limit`. При следующем вызове `ansible-playbook` изменения портов и размещений учитываются заново. Явное значение `{}` отключает обнаружение источников. См. [команду для проверки размещения и требования к Apply](../docs/guides/import-platform-service.md#самостоятельный-запуск-prometheus).

**Пример подключения ещё одного экспортёра.** Для нового типа `disk-stats` создайте каркас с `--id disk-stats --port 9201`. В его `service.yml` сохраните уже объявленные возможности и добавьте возможность сбора метрик.

```yaml
capabilities: [service.disk-stats, service.metrics.prometheus]
```

В роли экспортёра передайте службе `platform_disk_stats_port` и проверьте ответ `/metrics`. После выпуска обновлённого комплекта создайте экземпляр `qa-disk` на узле `192.0.2.1`, задайте порт `19201` и примените экспортёр до Prometheus. В списке целей появится группа `qa-disk` с адресом `192.0.2.1:19201`. Изменять Core или шаблон Prometheus для этого не нужно.

Например, разместите `qa-node` на трёх серверах, а `qa-cadvisor` на двух серверах с контейнерами. В «Сервисах» задайте для них порты `19100` и `18080`. На первом сервере с адресом `192.0.2.1` Prometheus будет опрашивать `192.0.2.1:19100` и `192.0.2.1:18080`. После изменения порта примените настройки экспортёра и Prometheus. Для каждого типа пакеты используют одну службу systemd на узел. Размещайте разные экземпляры одного типа на разных серверах.

Если экспортёры установлены вне Installer, укажите их адреса в `static_configs` самостоятельно. Для проверки ниже нужен хотя бы один адрес.

В `tasks/main.yml` добавьте задачи ниже. Сохраните перед ними задачу установки, только если выбрали ручной вариант. Веб-интерфейс использует [конфигурацию TLS Prometheus](https://prometheus.io/docs/prometheus/latest/configuration/https/). В этом примере systemd передаёт службе сертификат и ключ через `LoadCredential`. Изменение контрольной суммы открытого сертификата приводит к перезапуску службы с новыми материалами.

```yaml
- name: Проверить путь к данным Prometheus
  ansible.builtin.assert:
    that:
      - platform_prometheus_data_root is match('^/([A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+$')
      - "'..' not in platform_prometheus_data_root.split('/')"
      - "'.' not in platform_prometheus_data_root.split('/')"
      - platform_prometheus_data_root != (platform_data_root_directory | default('/var/lib') | regex_replace('/+$', ''))
    fail_msg: PROMETHEUS_DATA_PATH_INVALID

- name: Проверить существующий каталог
  ansible.builtin.stat:
    path: "{{ platform_prometheus_data_root }}"
    get_checksum: false
  register: prometheus_storage

- name: Проверить владельца каталога
  ansible.builtin.assert:
    that: >-
      not prometheus_storage.stat.exists or
      (prometheus_storage.stat.isdir and prometheus_storage.stat.pw_name | default('') == 'prometheus')
    fail_msg: PROMETHEUS_DATA_DIRECTORY_NOT_OWNED

- name: Создать каталог данных Prometheus
  ansible.builtin.file:
    path: "{{ platform_prometheus_data_root }}"
    state: directory
    owner: prometheus
    group: prometheus
    mode: '0750'
  when: not prometheus_storage.stat.exists

- name: Проверить и установить конфигурацию сбора метрик
  ansible.builtin.template:
    src: prometheus.yml.j2
    dest: /etc/prometheus/platform-installer.yml
    mode: '0644'
    validate: /usr/bin/promtool check config %s
  register: prometheus_config

- name: Настроить HTTPS в Prometheus
  ansible.builtin.copy:
    dest: /etc/prometheus/platform-web.yml
    mode: '0644'
    content: |
      tls_server_config:
        cert_file: /run/credentials/prometheus.service/cert
        key_file: /run/credentials/prometheus.service/key
  register: prometheus_web

- name: Определить версию сертификата
  ansible.builtin.stat:
    path: "{{ platform_pki_selected_consumer_plan.targetDirectory }}/certificate.pem"
    checksum_algorithm: sha256
  register: prometheus_cert

- name: Подготовить каталог настроек systemd
  ansible.builtin.file:
    path: /etc/systemd/system/prometheus.service.d
    state: directory
    mode: '0755'

- name: Передать службе сертификат и параметры запуска
  ansible.builtin.copy:
    dest: /etc/systemd/system/prometheus.service.d/platform-installer.conf
    mode: '0644'
    content: |
      [Service]
      # Сертификат {{ prometheus_cert.stat.checksum }}
      LoadCredential=cert:{{ platform_pki_selected_consumer_plan.targetDirectory }}/certificate.pem
      LoadCredential=key:{{ platform_pki_selected_consumer_plan.targetDirectory }}/private-key.pem
      ExecStart=
      ExecStart=/usr/bin/prometheus --config.file=/etc/prometheus/platform-installer.yml --storage.tsdb.path={{ platform_prometheus_data_root }} --web.config.file=/etc/prometheus/platform-web.yml --web.listen-address=:{{ platform_prometheus_port }}
  register: prometheus_unit

- name: Запустить Prometheus с актуальными настройками
  ansible.builtin.systemd_service:
    name: prometheus.service
    enabled: true
    daemon_reload: "{{ prometheus_unit.changed }}"
    state: "{{ 'restarted' if prometheus_unit.changed or prometheus_config.changed or prometheus_web.changed else 'started' }}"

- name: Дождаться готовности до публикации endpoint
  ansible.builtin.include_tasks: ready.yml
```

### Шаг 4. Реализовать проверку Prometheus

Создайте общий файл `tasks/ready.yml`. Его вызывают Apply после запуска службы и Verify при проверке. В SAN сертификата должен входить IP-адрес или DNS-имя, которое здесь используется как адрес узла.

```yaml
- name: Проверить готовность Prometheus на самом узле
  ansible.builtin.uri:
    url: "https://{{ ansible_host | default(inventory_hostname) }}:{{ platform_prometheus_port }}/-/ready"
    ca_path: "{{ platform_pki_selected_consumer_plan.targetDirectory }}/ca-chain.pem"
    validate_certs: true
    use_proxy: false
    status_code: 200
  register: prometheus_ready
  until: prometheus_ready.status | default(0) == 200
  retries: 15
  delay: 2
```

В `tasks/verify.yml` добавьте две задачи. В [ответе API Prometheus](https://prometheus.io/docs/prometheus/latest/querying/api/#targets) должны присутствовать все ожидаемые цели, каждая в состоянии `up`. Ожидание учитывает время первого опроса.

```yaml
- name: Проверить готовность Prometheus
  ansible.builtin.include_tasks: ready.yml

- name: Сверить адреса и состояние целей опроса
  ansible.builtin.uri:
    url: "https://{{ ansible_host | default(inventory_hostname) }}:{{ platform_prometheus_port }}/api/v1/targets?state=active"
    ca_path: "{{ platform_pki_selected_consumer_plan.targetDirectory }}/ca-chain.pem"
    validate_certs: true
    use_proxy: false
  register: prometheus_targets
  vars:
    jobs: "{{ (lookup('ansible.builtin.template', 'prometheus.yml.j2') | from_yaml).scrape_configs }}"
    expected_pairs: >-
      {%- set pairs = [] -%}
      {%- for job in jobs -%}
      {%- for address in job.static_configs | map(attribute='targets') | flatten -%}
      {%- set _ = pairs.append([job.job_name, address]) -%}
      {%- endfor -%}
      {%- endfor -%}
      {{ pairs | sort }}
    observed_pairs: "{{ observed | map(attribute='labels.job') | zip(observed | map(attribute='labels.instance')) | map('list') | sort }}"
    observed: "{{ prometheus_targets.json.data.activeTargets | default([]) }}"
  until: >-
    prometheus_targets.status | default(0) == 200 and
    expected_pairs | length > 0 and
    observed_pairs == expected_pairs and
    observed | rejectattr('health', 'equalto', 'up') | list | length == 0
  retries: 12
  delay: 5
```

### Шаг 5. Проверить пакет и выпустить комплект

Повторный импорт через `--package` после заполнения задач и шаблонов не нужен. При изменении описания параметров обновите схему по [разделу 5](#5-регистрация-и-генерация-файлов). Для проверки схемы и синтаксиса из корня исходников выполните следующие команды. Временный список узлов используется только для разбора плейбуков, подключения к серверам нет.

```bash
python3 ansible-core/tools/build_service_configuration_schema.py --service prometheus --check
export ANSIBLE_CONFIG="$PWD/ansible-core/ansible.cfg"
export ANSIBLE_COLLECTIONS_PATH="$PWD/ansible-core/collections:$PWD/services/prometheus:$PWD/services/haproxy:$PWD/services/bind:$PWD/services/keepalived"
inventory=$(mktemp)
printf '%s\n' 'localhost ansible_connection=local' '[platform_targets]' node1 node2 node3 > "$inventory"
ansible-playbook -i "$inventory" services/prometheus/playbooks/apply.yml --syntax-check
ansible-playbook -i "$inventory" services/prometheus/playbooks/verify.yml --syntax-check
rm -f -- "$inventory"
```

Проверьте роль на выделенных тестовых серверах, затем [соберите и проверьте комплект](#6-проверка-роли-и-выпуск-комплекта). Включите обновлённый `config/application.yml` в поставку Installer. Убедитесь, что в каталоге комплекта есть `prometheus`. Тестовый каталог `examples/catalog/service-catalog.yml` для этого не требуется.

Для существующего проекта поместите проверенный комплект в каталог `bundle/` проекта. Откройте «Проект» → «Набор установки» → «Проверить новый набор». Сверьте версию и контрольную сумму, выберите «Привязать» и подготовьте узел исполнения до состояния `READY`.

### Шаг 6. Назначить адрес и опубликовать endpoint

1. В «Топология» → «Точки входа» выберите существующую группу или нажмите «Добавить группу». Для примера задайте ID `ops` и домен `ops.example.org`. Сохраните изменения.
2. Разместите Keepalived и HAProxy на `node1` и `node2`. В «Точках входа» настройте для Keepalived группу `ops`, VRID и виртуальный IP с интерфейсом. Для HAProxy выберите ту же группу. Убедитесь, что DNS-имя `monitoring.ops.example.org` будет указывать на VIP. При внешнем DNS создайте запись в своей зоне.
3. В «Сертификатах» подготовьте TLS-профили. Сертификат HAProxy должен покрывать `monitoring.ops.example.org`. Для Prometheus выберите профиль `prometheus-tls` с адресами узлов в SAN. HAProxy должен доверять центру сертификации Prometheus. В примере оба профиля используют один CA.
4. В «Топологии» нажмите «Добавить экземпляр». Укажите ID `monitoring`, тип `prometheus`, режим `standalone`. Нажмите «Добавить в черновик» и сохраните проект. Выберите сохранённый экземпляр, нажмите «Добавить размещение», назначьте `node1` и `node2`, примените изменения к черновику.
5. В «Сервисах» выберите для `monitoring` порт `9090` и TLS-профиль `prometheus-tls`. В «Топология» → «Точки входа» в списке «Назначения consumers» выберите группу `ops` для `monitoring`. Сохраните проект.
6. Проверьте проект. В разделе «Установка» выберите «Сформировать свежий план». Убедитесь, что выбраны нужные узлы и источники RPM, а экспортёры и провайдеры будут готовы к проверке Prometheus. После проверки плана выберите «Одобрить и начать установку». Проверьте результаты Apply и Verify.

В сохранённом проекте назначение соответствует следующему фрагменту `platform_desired_state`. Здесь показаны группа, потребитель и экспортёры с переопределёнными портами. Размещения и провайдеры задаются отдельно. Вводить фрагмент повторно после настройки в Installer не требуется.

```yaml
endpointGroups:
  ops:
    address: {domain: ops.example.org, wildcard: false}
serviceDeployments:
  qa-node:
    serviceType: node-exporter
    mode: standalone
    configuration: {port: 19100}
  qa-cadvisor:
    serviceType: cadvisor
    mode: standalone
    configuration: {port: 18080}
  monitoring:
    serviceType: prometheus
    mode: standalone
    endpointGroup: ops
    configuration:
      port: 9090
      tlsProfile: prometheus-tls
```

Имя формируется из **ID экземпляра** и домена группы. Для `monitoring` получится `monitoring.ops.example.org`. Для публикации достаточно назначения группы с работающими провайдерами. Параметры `haproxy.backend` нужны только для [переопределения настроек](../docs/guides/import-platform-service.md#haproxy).

### Шаг 7. Проверить результат

- **На узле Prometheus** задачи роли проверяют [готовность](https://prometheus.io/docs/prometheus/latest/management_api/#readiness-check) и цели опроса по HTTPS на порту 9090.
- **На узлах HAProxy** [общий хук](../services/integrations/playbooks/apply-endpoint.yml) в Apply вызывает подготовку, активацию и перечитывание конфигурации. В Verify [роль провайдера](../services/haproxy/ansible_collections/platform/haproxy/roles/haproxy/tasks/endpoint_verify.yml) выбирает backend, выполняет применимые к нему проверки, проверяет синтаксис активной конфигурации, состояние службы и порты. Дублировать эти задачи в роли Prometheus не требуется.
- **На узле исполнения** тот же хук запускает [проверку DNS и HTTPS](../services/integrations/tasks/probe-endpoint.yml), если определены провайдеры HAProxy и получен список имён для проверки. При внешнем DNS такой список может отсутствовать.
- **Со стороны клиента** можно дополнительно проверить DNS, доверие к сертификату HAProxy и ответ Prometheus через VIP. Для команды ниже укажите в `CA_FILE` путь к публичной цепочке CA клиентского подключения. Ожидается HTTP 200.

```bash
curl --cacert "$CA_FILE" --silent --show-error --output /dev/null \
  --write-out '%{http_code}\n' https://monitoring.ops.example.org/-/ready
```

#### Если HAProxy и Prometheus размещены на разных узлах

Если Prometheus размещён только на `node3`, а HAProxy на `node1` и `node2`, Installer выполняет один запуск Ansible на каждую операцию. Для этого примера с внешним DNS и в Apply, и в Verify используется `--limit localhost:node1:node2:node3`.

| Узлы | Что на них выполняется |
|---|---|
| `node3` | Роль Prometheus и её проверка. В Apply также выполняются установка RPM и доставка материалов PKI. |
| `node1`, `node2` | Хук HAProxy для экземпляра `monitoring`. В Apply он обновляет маршрут на обоих серверах, в Verify проверяет его без изменений. |
| `localhost` | Расчёт размещений и провайдеров, проверка внешнего адреса при наличии данных для проверки. |

При использовании BIND в область Apply также входят первичные узлы соответствующих зон. Для ручного вызова укажите точный состав узлов с учётом провайдеров. [Проверка размещения](../ansible-core/playbooks/check-service-placement.yml) остановит запуск до установки при неполном или избыточном списке. Отдельная полная синхронизация HAProxy для обычной публикации не нужна.
