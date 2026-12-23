# Создание библиотеки с приложением

## Назначение и состав пакетов

**Пакет приложения** описывает, какой контейнерный образ требуется приложению, какой командой его запускать и какие файлы конфигурации передавать в контейнер. Манифест `application.yml` содержит имя и версию пакета, перечень файлов и путь к шаблону Docker Compose. Файл `defaults/main.yml` содержит исходные настройки приложения. Шаблоны определяют, как эти настройки попадут в Compose и в конфигурацию самой программы.

**Пакет библиотеки** объединяет приложения, которые вы устанавливаете вместе. Манифест `library.yml` описывает файлы библиотеки. В `defaults/main.yml` библиотеки каждому приложению соответствует **слот** с именем и ссылкой на точную версию пакета. По ключу слота в проекте выбирают приложение и задают его параметры.

**Экземпляр библиотеки** связывает пакет с конкретной установкой. В проекте для экземпляра указываются версия библиотеки, выбранные слоты, развёртывание Docker и серверы размещения. Значения из пакетов действуют по умолчанию. Настройки экземпляра позволяют изменить, например, опубликованный порт или параметр конфигурации для одной установки.

## Пример создания и размещения библиотеки

Библиотека `status-suite` содержит приложение `status-web` под именем слота `web`. В примере экземпляр библиотеки называется `site-a`. Приложение запускает Nginx и отвечает на запрос `/status` через порт `28180`. Имя экземпляра и опубликованный порт задаются при размещении в проекте.

Для подготовки пакетов достаточно текстового редактора. Для размещения понадобится проект с сервером в inventory и настроенным развёртыванием Docker. В примере они называются `node1` и `docker`. Для установки образ Nginx должен быть доступен узлу из разрешённого реестра или офлайн-комплекта.

### 1. Структура каталогов

Исходные файлы группируются по типу, имени и версии пакета. Все пути в манифесте отсчитываются от каталога версии.

```text
application-packages/status-web/1.0.0/
├── application.yml
└── roles/application_status-web/
    ├── defaults/main.yml
    └── templates/
        ├── compose.yml.j2
        └── default.conf.j2

library-packages/status-suite/1.0.0/
├── library.yml
├── files/.env
└── roles/library_status-suite/
    ├── defaults/main.yml
    └── templates/.base_compose.yml.j2
```

### 2. Файлы приложения

**`application.yml`** описывает пакет приложения. Поле `files` содержит список файлов поставки, а `render.compose_template` указывает путь к шаблону запуска контейнера. Сам манифест учитывается автоматически.

```yaml
apiVersion: platform.installer/application-package/v1alpha1
kind: ApplicationPackage
name: status-web
version: 1.0.0
files:
  - roles/application_status-web/defaults/main.yml
  - roles/application_status-web/templates/compose.yml.j2
  - roles/application_status-web/templates/default.conf.j2
render:
  compose_template: roles/application_status-web/templates/compose.yml.j2
```

**`roles/application_status-web/defaults/main.yml`** задаёт настройки приложения по умолчанию. Раздел `defaults` определяет образ, команду запуска и именованный порт `http`. Поле `container` задаёт порт внутри контейнера. Поле `published` задаёт порт на сервере. Значение `status_text` используется в ответе Nginx.

```yaml
platform_application_definition:
  name: status-web
  version: 1.0.0
  connections: {}
  defaults:
    image: docker.io/library/nginx:1.28.0-alpine
    user: "0:0"
    command: [nginx, -g, "daemon off;"]
    restart: unless-stopped
    environment: {}
    ports:
      http: {container: 8080, published: 18080}
    parameters:
      status_text: ready
    readiness: {mode: container, retries: 10, delay: 2}
    config_files:
      - template: roles/application_status-web/templates/default.conf.j2
        destination: default.conf
        mode: "0644"
```

**`roles/application_status-web/templates/default.conf.j2`** содержит шаблон конфигурации Nginx. Installer подставит итоговые значения и запишет результат под именем `default.conf` в каталог конфигурации экземпляра. Выражения между `{{` и `}}` обрабатывает Jinja. Порт читается из тех же настроек, которые использует Compose.

```jinja
server {
    listen {{ application_effective.ports.http.container }};
    location /status {
        default_type text/plain;
        return 200 "{{ application_instance_id }} {{ application_parameters.status_text }}\n";
    }
}
```

**`roles/application_status-web/templates/compose.yml.j2`** содержит шаблон сервиса Docker Compose. Он подключает общую конфигурацию библиотеки через `extends`, публикует порты и монтирует подготовленный файл туда, где его ожидает Nginx. Метки связывают запущенный контейнер с проектом, экземпляром и версией конфигурации.

```jinja
services:
  {{ application_instance_id }}:
    extends:
      file: {{ application_runtime.base_compose_path | to_json }}
      service: {{ application_runtime.base_service | to_json }}
    image: {{ application_runtime.image | to_json }}
    container_name: {{ application_runtime.container_name | to_json }}
    entrypoint: {{ application_effective.command | to_json }}
    command: []
    user: {{ application_effective.user | to_json }}
    restart: {{ application_effective.restart | to_json }}
    environment:
{{ application_environment | to_nice_yaml(indent=2) | indent(6, true) }}
    labels:
      platform.installer.project: {{ application_project_id | to_json }}
      platform.installer.library: {{ library_runtime.library_id | to_json }}
      platform.installer.instance: {{ application_instance_id | to_json }}
      platform.installer.host: {{ library_runtime.host_id | to_json }}
      platform.installer.config-digest: {{ application_config_digest | to_json }}
    ports:
{% for name, port in application_effective.ports.items() %}
      - "0.0.0.0:{{ port.published }}:{{ port.container }}"
{% endfor %}
    volumes:
      - {{ (application_runtime.config_path ~ '/default.conf:/etc/nginx/conf.d/default.conf:ro') | to_json }}
```

### 3. Файлы библиотеки

**`library.yml`** описывает пакет библиотеки. У обоих типов пакетов один префикс `apiVersion`. Вид пакета задаёт `kind`. Раздел `render` определяет исходный шаблон, имя итогового файла и имя общего сервиса, который приложения смогут наследовать.

```yaml
apiVersion: platform.installer/application-package/v1alpha1
kind: LibraryPackage
name: status-suite
version: 1.0.0
files:
  - roles/library_status-suite/defaults/main.yml
  - roles/library_status-suite/templates/.base_compose.yml.j2
  - files/.env
render:
  base_compose_template: roles/library_status-suite/templates/.base_compose.yml.j2
  base_compose_filename: .base_compose.yml
  base_service: base
```

**`roles/library_status-suite/defaults/main.yml`** задаёт состав библиотеки. Каждая запись в `slots` задаёт именованное место для приложения. Имя слота выбирает автор библиотеки. Здесь `web` ссылается на точную версию `status-web@1.0.0`. В проекте приложение выбирают и настраивают по ключу `web`.

```yaml
platform_library_definition:
  name: status-suite
  version: 1.0.0
  slots:
    web:
      applicationRef: status-web@1.0.0
      required: true
  connection_defaults: {}
  shared_secrets: {}
```

**`files/.env`** хранит общие значения для Compose. Секреты в этот файл не записывайте. В примере файл содержит название площадки.

```dotenv
SITE_LABEL=demo
```

**`roles/library_status-suite/templates/.base_compose.yml.j2`** задаёт общие настройки сервисов библиотеки. Ключ `base` должен совпадать с `render.base_service`. Выражение `${SITE_LABEL}` читает значение из окружения Compose. Через `extends` приложение получит переменную `SITE_LABEL`.

```yaml
services:
  base:
    environment:
      SITE_LABEL: ${SITE_LABEL}
```

### 4. Импорт пакетов

1. В Installer откройте «Импорт пакета…». Выберите тип «Приложения — вся папка application-packages» и папку `application-packages` из шага 1. Нажмите «Проверить импорт», проверьте состав пакета и подтвердите сохранение.
2. Снова откройте импорт, выберите «Библиотека», введите имя `status-suite` и укажите папку **`library-packages/status-suite/1.0.0`**, в которой лежит `library.yml`. Проверьте состав библиотеки и подтвердите сохранение. Версию Installer читает из манифеста.
3. Создайте экземпляр библиотеки `site-a`, выберите пакет `status-suite@1.0.0`, развёртывание Docker и сервер. Включите слот `web`. В настройках слота укажите опубликованный порт `28180` и параметр `status_text` со значением `online`.

### 5. Настройки экземпляра и размещения

В inventory те же настройки представлены двумя записями. Фрагменты ниже дополняют существующий проект с контрактом `platform.installer/project-desired-state/v3alpha1`.

В `inventory/group_vars/all/platform-installer.yml` хранится выбор библиотеки и настройки экземпляра. Если нужны значения пакета без изменений, для выбранного слота достаточно записи `web: {}`.

```yaml
platform_desired_state:
  applicationLibraryDeployments:
    site-a:
      libraryRef: status-suite@1.0.0
      runtimeRef: docker
      applications:
        web:
          overrides:
            ports:
              http: {container: 8080, published: 28180}
            parameters:
              status_text: online
```

В `inventory/host_vars/node1/platform-installer.yml` указывается размещение экземпляра. Пустая карта означает размещение с настройками экземпляра. На этом сервере должно быть размещено и выбранное развёртывание Docker.

```yaml
platform_application_libraries:
  site-a: {}
```

После сохранения проекта выполняется Project Verify. В результатах проверки следует сверить версию приложения и размещение с настройками экземпляра. Для установки требуется построить план по сохранённой версии проекта, проверить состав операций, подтвердить план и запустить выполнение.

После успешной установки запрос с сервера `node1` к `http://localhost:28180/status` должен вернуть `web-site-a online`. В первой части ответа Nginx выводит ключ слота `web` и имя экземпляра библиотеки `site-a`. Во второй части вы увидите значение параметра `status_text`.

## Добавление второго приложения

1. Создать соседний каталог `application-packages/<имя>/1.0.0/` по образцу шага 2. Указать новое имя в манифесте, путях роли и `platform_application_definition.name`. Указать образ, команду, конфигурацию и шаблон Compose.
2. В `slots` библиотеки добавить новый ключ с `applicationRef: <имя>@1.0.0`. Для необязательного приложения указать `required: false`.
3. Импортировать новое приложение и обновлённую библиотеку, затем выбрать новый слот в нужном экземпляре. Для двух приложений на одном адресе сервера требуются разные опубликованные порты.

Рабочие файлы, по которым составлен пример, находятся в [проекте application-runtime](../examples/valid/application-runtime). Дополнительные параметры описаны в [справочнике пакетов](package-reference.md).
