# Создание и импорт сервиса

Инструмент запускается в рабочей копии исходников на узле разработки RED ОС с Python и PyYAML. Входные плейбуки и пакеты должны быть проверены автором поставки. Они будут исполняться с правами, указанными в плейбуке. Новый тип получает следующий приоритет в `config/application.yml` для планирования через Installer. Если сервис зависит от других, проверьте порядок перед сборкой. После ревью изменений применяются штатные процедуры сборки runtime bundle и установки.

## Создание каркаса

Выполните из корня исходников одну команду для нужного варианта. Идентификатор сервиса содержит строчные латинские буквы, цифры и дефисы, начинается с буквы. Длина — до 63 символов.

| Возможности | Команда |
|---|---|
| Только роль, Apply и Verify | `python3 ansible-core/tools/import_platform_service.py --id sample-service` |
| TLS без публикации | `python3 ansible-core/tools/import_platform_service.py --id sample-service --tls` |
| HTTP через HAProxy | `python3 ansible-core/tools/import_platform_service.py --id sample-service --haproxy --port 8080` |
| TLS и HAProxy | `python3 ansible-core/tools/import_platform_service.py --id sample-service --tls --haproxy --port 8443` |

Опция `--data-directory` добавляет редактируемый параметр `dataRoot` и проекцию `x-dataDirectoryProjection`. Для `sample-service` роль получает `platform_sample_service_data_root`. По умолчанию путь состоит из общего каталога данных проекта и ID экземпляра. Явное значение заменяет весь путь. Создание каталога, права и передачу пути службе задайте в задачах роли.

Добавьте `--rpm sample-service`, если Apply должен установить этот пакет через штатный механизм выбора источника. По умолчанию список RPM пуст. Опция `--port` задаёт редактируемый порт от 1 до 65535. Для HAProxy он обязателен. Для сервиса без HAProxy порт можно указать отдельно.

Для нового сервиса запустите генератор один раз. Он создаст пакет `services/sample-service/`, сформирует схему и добавит тип в `serviceExecutionPriorities` файла `config/application.yml`. Отдельная регистрация в контроллере выполнения не требуется. По умолчанию тестовый каталог и проекты из примеров остаются без изменений. Если пакет с тем же идентификатором уже существует и отличается от создаваемого, генератор остановится и сохранит авторские правки.

| Файл внутри пакета | Назначение |
|---|---|
| `service.yml` | Тип сервиса, размещение по серверам, настройки, точки входа ролей, listener и возможности интеграции |
| `compatibility.yml` | Заявленная платформа для последующей проверки |
| `configuration.schema.json` | Производная схема, которую обновляет генератор |
| `playbooks/apply.yml`, `playbooks/verify.yml` | Проверка размещения, загрузка параметров Core, выбранные интеграции и вызов роли |
| `ansible_collections/platform/sample_service/roles/sample_service/defaults/main.yml` | Значения параметров роли по умолчанию |
| `ansible_collections/platform/sample_service/roles/sample_service/tasks/main.yml` | Авторские задачи настройки и запуска |
| `ansible_collections/platform/sample_service/roles/sample_service/tasks/verify.yml` | Авторская проверка работоспособности без изменений |

Заполните два файла в `tasks/` обычными списками задач Ansible. Пока файл пуст, соответствующий плейбук завершается с указанием его пути до установки RPM и подготовки PKI этим плейбуком. Если задан `--port`, в Apply используйте `platform_sample_service_port` для настройки приложения и дождитесь готовности до возврата из роли. В Verify проверяйте тот же порт и протокол.

### После редактирования роли

Если менялись только задачи, плейбуки или шаблоны, **повторный импорт через `--package` и обновление схемы не нужны**. Переходите сразу к проверке плейбуков.

Если изменили описание параметров в `service.yml`, согласуйте его с `defaults/main.yml` и обновите схему этого сервиса. Для Prometheus команда выглядит так.

```bash
python3 ansible-core/tools/build_service_configuration_schema.py --service prometheus
```

1. Проверьте плейбуки Apply и Verify.
2. Соберите, проверьте и опубликуйте runtime bundle с изменённой ролью.
3. В Installer выберите обновлённый bundle, настройте размещение и параметры сервиса, сохраните проект.
4. Постройте и подтвердите план перед запуском Apply, затем выполните Verify.

### TLS

Опция `--tls` (также `--tls-profile`) добавляет настройку `tlsProfile` с выбором из профилей проекта. Переменная `platform_sample_service_tls_profile` в `defaults/main.yml` изначально пустая. В Installer выберите профиль на странице «Сервисы». Параметры CA, сертификата, SAN и области действия задаются в разделе «Сертификаты».

Apply подключает `pki-apply.yml`, Verify — `pki-resolve.yml`. В обоих случаях перед авторскими задачами выбирается план PKI текущего узла, развёртывания и профиля. Каталог материалов доступен как `platform_pki_selected_consumer_plan.targetDirectory`. Для PEM используйте файлы `certificate.pem`, `private-key.pem` и `ca-chain.pem`. Подключение этих файлов к приложению и проверку его TLS API выполняют авторские задачи.

### HAProxy

Опция `--haproxy` (также `--publish-endpoint`) добавляет `endpoint` и `x-haproxyBackendDefaults` в `service.yml`. При создании каркаса генератор подключает [общий хук](../../services/integrations/playbooks/apply-endpoint.yml) в Apply и Verify. В Apply роль HAProxy публикует backend, в Verify выполняет проверку без изменений. При импорте через `--apply` и `--verify` генератор подключает тот же хук и переносит задачи сервиса в группу `platform_service_targets`.

Для публикации назначьте экземпляру `endpointGroup` с провайдерами Keepalived и HAProxy. Installer включает в `--limit` серверы источника и провайдеров. Роль источника выполняется только на узлах временной группы `platform_service_targets`. См. [пример раздельного размещения](../../user_docs/create-service.md#если-haproxy-и-prometheus-размещены-на-разных-узлах).

По умолчанию включены `balance: roundrobin`, `check: true`, `fall: 3`, `rise: 2`. С `--tls` соединение HAProxy с сервисом использует `ssl: true` и `sslVerify: required`, иначе `ssl: false`. Таймауты, лимит соединений и HTTP-проверку можно задать при создании через `--haproxy-backend backend.yml`. Пример файла со всеми поддерживаемыми полями для HTTPS:

```yaml
balance: leastconn
check: true
fall: 3
rise: 2
ssl: true
sslVerify: required
checkInterval: 3s
timeoutConnect: 4s
timeoutServer: 30s
maxconn: 125
httpCheck: {method: GET, path: /ready, expectedStatus: 200}
```

```bash
python3 ansible-core/tools/import_platform_service.py --id sample-service \
  --tls --haproxy --port 8443 --haproxy-backend backend.yml
```

Файл может содержать только требуемые изменения. `sslVerify` применим при `ssl: true`, а `fall`, `rise` и `httpCheck` — при `check: true`. Для конкретного развёртывания значения переопределяются в `serviceDeployments.<id>.haproxy.backend`.

## Импорт готовых плейбуков или пакета

Для одного RPM и двух самостоятельных плейбуков с одним play на `platform_targets`:

```bash
python3 ansible-core/tools/import_platform_service.py --id my-api --rpm my-api \
  --apply ./my-api-apply.yml --verify ./my-api-verify.yml \
  --port 8443 --tls-profile --publish-endpoint
```

Установка RPM выполняется до переданных Apply-тасков. Используйте `platform_my_api_port` в обоих плейбуках. Если добавите `--data-directory`, путь к данным будет доступен в `platform_my_api_data_root`. При выборе TLS роль получает `platform_pki_selected_consumer_plan.targetDirectory`. Настройку самого приложения, проверку сертификата и готовности описывает автор. Опция `--publish-endpoint` подключает штатный хук после Apply. Для локального сервиса опустите этот флаг.

Если у вас уже есть готовый пакет вне репозитория, для его первой регистрации укажите каталог с `service.yml`, плейбуками и ролью. Например, для пакета в соседнем каталоге выполните следующую команду.

```bash
python3 ansible-core/tools/import_platform_service.py --id my-api --package ../my-api
```

## Обновление тестового каталога и примеров

Добавьте `--update-fixtures` при создании или импорте, если сервис нужен в тестовых проектах. Флаг добавляет манифест в `SOURCES` файла `ansible-core/tools/build_fixture_catalog.py`, пересобирает `examples/catalog/service-catalog.yml` и обновляет `catalogLock.digest` в проектах из `examples/valid/`, `examples/invalid/` и `ansible-core/examples/`. При сборке runtime bundle каталог формируется отдельно из манифестов сервисов.

Если уже зарегистрированный Prometheus понадобился именно в тестовом каталоге, передайте существующий пакет с `--update-fixtures` и проверьте результат. Для обычной сборки runtime bundle этот шаг пропускают.

```bash
python3 ansible-core/tools/import_platform_service.py --id prometheus --package ./services/prometheus --update-fixtures
python3 ansible-core/tools/build_fixture_catalog.py --check
```

## Podman и Prometheus

### Создание нового Prometheus с TLS и HAProxy

В [пошаговом примере Prometheus с нуля](../../user_docs/create-service.md#8-как-добавить-prometheus-с-tls-и-endpoint-через-haproxy) показаны генерация с `--rpm` и без него, задачи Apply и Verify, подключение TLS, выбор группы точек входа и проверка опубликованного адреса.

В этом репозитории уже есть [пакет Prometheus](../../services/prometheus/service.yml) с HTTP на порту 9090. Команду ниже выполняют один раз при создании нового типа в рабочей копии без `services/prometheus/`.

```bash
python3 ansible-core/tools/import_platform_service.py --id prometheus \
  --rpm golang-github-prometheus --port 9090 --tls --haproxy --data-directory
```

### Размещение сервисов из репозитория

Тестовый inventory находится в `ansible-core/tests/fixtures/podman-monitoring/inventory`. На node1 и node2 запускается пользовательский сокет Podman. TLS API доступен на адресе каждого узла и порту 2377, порт меняется через настройку `port`. Системная служба stunnel работает от пользователя Podman, использует systemd credentials и требует сертификат клиента от доверенного CA. Держите CA профиля отдельно от сертификатов посторонних сервисов. Доступ к API даёт права пользователя контейнеров. Профилю для встроенной проверки нужны serverAuth, clientAuth и SAN адреса узла.

На node3 работает Prometheus. В проект включены отдельные пакеты `node-exporter` и `cadvisor`. Весь список целевых серверов и размещения Podman/Docker берутся из обычного inventory. Следующая команда создаёт новый вариант inventory с Prometheus на node2. Можно повторять `--prometheus-host` для нескольких реплик.

```bash
project=ansible-core/tests/fixtures/podman-monitoring
python3 ansible-core/tools/place_monitoring.py \
  --inventory "$project/inventory/hosts.yml" \
  --platform-vars "$project/inventory/group_vars/all/platform.yml" \
  --prometheus-host node2 --output /tmp/monitoring-hosts.yml
```

После изменения размещений runtime повторите команду, проверьте diff и сохраните выбранный результат как inventory проекта. Пример использует плоские `all.hosts` и `all.children.platform_targets.hosts`. Команда обновляет размещения экспортёров в новом inventory. Удаление прежних процессов с хостов требует отдельной операции.

При прямом вызове Ansible укажите ID развёртывания и точный список узлов экземпляра, его провайдеров и `localhost`. Для проекта из примера это `engine → node1:node2`, `nodes → node1:node2:node3`, `containers → node1:node2` и `monitoring → node3`. Например, проверить размещение Podman без установки можно так:

```bash
ansible-playbook -i "$project/inventory/hosts.yml" services/podman/playbooks/apply.yml \
  -e platform_execution_service_deployment=engine --limit localhost:node1:node2 \
  --tags platform_check_placement
```

### Самостоятельный запуск Prometheus

Для прямого запуска достаточно передать ID экземпляра и точный список узлов. Перейдите в корень исходников или рабочего комплекта. Следующая команда проверяет размещение и вычисляет параметры сервисов без установки пакетов и запуска служб. Путь к inventory в примере указан для исходников.

```bash
export ANSIBLE_CONFIG="$PWD/ansible-core/ansible.cfg"
export ANSIBLE_COLLECTIONS_PATH="$PWD/ansible-core/collections:$PWD/services/prometheus:$PWD/services/haproxy:$PWD/services/bind"
project=ansible-core/tests/fixtures/podman-monitoring
ansible-playbook -i "$project/inventory/hosts.yml" services/prometheus/playbooks/apply.yml \
  -e platform_execution_service_deployment=monitoring --limit localhost:node3 \
  --tags platform_check_placement
```

Переменная `platform_resolved_services` вычисляется один раз за запуск по группам и переменным полного inventory. Разместите `platform_desired_state` в `inventory/group_vars/all`, а `platform_deployments` и `ansible_host` задайте для узлов группы `platform_targets`. При необходимости укажите абсолютный `platform_service_catalog_path` в общих переменных. По умолчанию используется `catalog/service-catalog.yml` рабочего комплекта. При запуске из исходников без этого файла Core собирает каталог в памяти по манифестам используемых типов в `services/`. Ошибку явно указанного каталога нужно исправить.

Для полного Apply снимите фильтр тегов. Если требуется установка RPM, заранее подготовьте утверждённые источники `platform_artifact_source_authorities_by_deployment` или разрешённые для узла `platform_resolved_artifact_sources`. При прямом запуске задайте также переменные самой роли, если они отличаются от defaults. Для проверки работающего Prometheus используйте `verify.yml` без фильтра тегов. При наличии провайдеров включите их узлы в `--limit`.

В Installer карта сервисов вычисляется при построении плана. Контроллер передаёт её через внутренний `resolved-services.json`. Создавать этот файл самостоятельно не нужно. [Пример добавления экспортёра](../../user_docs/create-service.md#шаг-3-настроить-сбор-метрик-и-https) использует возможность `service.metrics.prometheus` для сбора по HTTP с пути `/metrics`. Она не изменяет порядок установки.

По умолчанию Prometheus опрашивает node_exporter на 9100 и cAdvisor на 8080. Задайте порт каждого экземпляра через `configuration.port`. Prometheus группирует адреса по ID экземпляра, используя его фактический порт. Verify сверяет пары «ID экземпляра и адрес» и ожидает состояние `up` для каждой цели. Каталог для `monitoring` по умолчанию расположен в `<общий каталог данных>/monitoring`. Параметр `configuration.dataRoot` задаёт полный путь вместо вычисленного. Применяйте экспортёры до этой проверки. Для публикации Prometheus назначьте развёртыванию `monitoring` настроенную группу `endpointGroup` с размещёнными провайдерами. Маршрут ведёт к HTTP backend на выбранном порту Prometheus, по умолчанию 9090. Podman публикует только собственный mTLS listener.

```bash
python3 ansible-core/tests/test_service_import_monitoring.py
python3 ansible-core/tools/build_service_configuration_schema.py --check \
  --service podman --service prometheus --service node-exporter --service cadvisor
```
