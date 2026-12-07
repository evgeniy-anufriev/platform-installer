# Подключение OPC UA клиента ЦСПА к серверам СДКУ

Скопируйте [connection.yml.j2](assets/config/connection.yml.j2) в каталог
`assets/config/` пакета клиента. В массив `files` его `application.yml`
добавьте строку `"assets/config/connection.yml.j2"`.

В defaults роли клиента дополните существующие разделы:

```yaml
platform_application_definition:
  defaults:
    parameters:
      OPCUA_SERVER_PLACEMENTS: >-
        {{ application_topology.get('sdku-main', {}).get('opc-ua-server', {}).get('placements', {})
           | dict2items | map(attribute='value') | list }}
    config_files:
      - template: assets/config/connection.yml.j2
        destination: connection.yml
        mode: '0644'
```

Укажите ID экземпляра СДКУ вместо `sdku-main` и ID размещённого слота
вместо `opc-ua-server`, если в вашем проекте они отличаются. Шаблон берёт
адрес и опубликованный OPC UA порт (`port-2` в пакете сервера СДКУ)
отдельно для каждого хоста и сортирует список по ID хоста.

Если в проекте нет этого экземпляра СДКУ, слота сервера или его размещений,
клиент получает `opcua.client.config.connections: []`. При обновлении
ранее импортированного примера замените и выражение `OPCUA_SERVER_PLACEMENTS`
в defaults, и шаблон: параметр вычисляется до формирования файла.

Если клиент уже монтирует управляемый `connection.yml`, замените его запись
в `config_files` и сохраните прежний `destination`. Иначе смонтируйте
сгенерированный файл из каталога конфигурации экземпляра по пути, который
читает клиент. После изменения пакета обновите его digest и переимпортируйте его.
