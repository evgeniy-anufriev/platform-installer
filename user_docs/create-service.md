# Добавление нового инфраструктурного сервиса

Инфраструктурный сервис — устанавливаемая и проверяемая средствами Ansible служба, например Chrony, PostgreSQL или Redis. **Тип сервиса** определяет доступные режимы, параметры, роли участников и способ установки. **Экземпляр сервиса** выбирает один из этих режимов и связывает тип с конкретными серверами проекта. Один тип может использоваться в нескольких проектах.

Для добавления собственного типа требуются исходный код Platform Installer, Ansible-коллекция сервиса и выпуск обновлённого комплекта исполнения (runtime bundle). Из этого комплекта Installer читает рабочий каталог сервисов, а узел исполнения получает playbook-файлы. После привязки комплекта к проекту новый тип становится доступен для размещения в «Топологии». Для добавления ещё одного экземпляра уже поставляемого типа достаточно начать с [настройки проекта](#7-создание-экземпляра-в-проекте).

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

После добавления пакета требуется согласовать каталог примеров, контроллер исполнения и конфигурацию Installer.

| Расположение | Необходимое действие |
|---|---|
| [Генератор схем конфигурации](../ansible-core/tools/build_service_configuration_schema.py) | Генератор автоматически находит `services/*/service.yml`. Создать `services/<тип>/configuration.schema.json` из настроек манифеста командами ниже. |
| [Генератор каталога примеров](../ansible-core/tools/build_fixture_catalog.py) | Добавить в `SOURCES` пару вида `("chrony", REPOSITORY / "services" / "chrony" / "service.yml")` с новым идентификатором. Сгенерировать каталог и обновить ссылки на версии и контрольные суммы в проектах-примерах. |
| [Контроллер исполнения](../ansible-core/tools/execution_controller.py) | Добавить идентификатор в `SERVICE_TYPES`. Для операций `SERVICE_APPLY` и `SERVICE_VERIFY` контроллер проверяет тип и вызывает `services/<тип>/playbooks/apply.yml` или `verify.yml`. Возможна ситуация, когда тип уже виден в каталоге, но его запуск ещё отклоняется контроллером. |
| [Конфигурация Installer](../config/application.yml) | Добавить одну запись вида `{serviceType: chrony, priority: 0}` в `serviceExecutionPriorities`, подставив новый тип и требуемый неотрицательный приоритет. Запись должна быть уникальна по типу. Несколько разных типов могут иметь одинаковое число. |
| [Сборщик рабочего комплекта](../ansible-core/tools/build_execution_runtime_bundle.py) | При сборке рабочий каталог формируется автоматически из `services/*/service.yml`. В него попадут файлы нового пакета и обновлённый контроллер. Каталог примеров генерируется отдельно. |

Команды выполняются из корня актуального дерева исходников на узле исполнения с подготовленной средой Core. Значение `SERVICE_ID` должно совпадать с именем нового каталога. Генератор каталога попутно обновляет `catalogLock` у сопровождаемых проектов-примеров.

```sh
SERVICE_ID=chrony
python3 ansible-core/tools/build_service_configuration_schema.py --service "$SERVICE_ID"
python3 ansible-core/tools/build_fixture_catalog.py

python3 ansible-core/tools/build_service_configuration_schema.py --service "$SERVICE_ID" --check
python3 ansible-core/tools/build_fixture_catalog.py --check
```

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
