# `platform.dns_client.dns_client`

Настраивает split DNS из одной ссылки на BIND deployment. При наличии unit
выбирается systemd-resolved; иначе NetworkManager используется только с
поддерживаемым per-domain adapter.

Запуск: `apply.yml`, `verify.yml` и controller-only `projection.yml`. В desired
state настраиваются `dnsServerRef` и placement. `platform_dns_client_phase` —
lifecycle control, а не параметр обычного operator apply.

Адреса серверов и route domains — derived runtime projection. Не заменяйте
`/etc/resolv.conf`, Platform resolved drop-in или NetworkManager fragments:
role безопасно прекращает работу, если не может владеть split-DNS adapter.

### ALT c10f2 и p11 с systemd-networkd

Требуются активные systemd-resolved и systemd-networkd, локальный
слушатель 127.0.0.53, один интерфейс с DNS по умолчанию и отдельный
файл .network для него. Роль не устанавливает пакеты и не переключает
менеджер сети. На ALT с NetworkManager без resolved действует прежняя
проверка поддержки dnsmasq.

Только для штатной ссылки systemd-resolved на uplink роль меняет цель
на `/run/systemd/resolve/stub-resolv.conf`. Обычные файлы и посторонние
ссылки запрещены. Если маршрут остальных доменов ещё не закреплён,
роль добавляет `Domains=~.` в собственный фрагмент
`/etc/systemd/network/<имя>.network.d/<префикс>installer-dns.conf`.
Для зоны проекта используется более точный маршрут в resolved.conf.d.
Роль сохраняет DNS и домены интерфейса и не перезапускает сеть.

При ошибке Apply роль пытается восстановить прежние файлы, ссылку
и домены интерфейса. Если восстановление не удалось, она возвращает
`DNS_CLIENT_ALT_ROLLBACK_FAILED`. Verify проверяет настройки, маршруты
и адрес основного сервера через системный резолвер без изменения узла.
