# `platform.core.pki_deploy`

Атомарно развёртывает target-owned files из уже разрешённых PKI plans; это target
часть `pki-apply.yml`. Устанавливает CA каждого используемого authority в системное
хранилище доверия (`/etc/pki/ca-trust/source/anchors`) и запускает
`update-ca-trust`. Якоря именуются хэшами проекта и authority: разные проекты
сосуществуют. Установленные якоря намеренно сохраняются. Обновление хранилища
запускается при каждом PKI-развёртывании, поэтому повтор после ошибки
`update-ca-trust` восстанавливает системное состояние.
PKI настраивается через
desired state/materialization, а не ручной подменой destination files.

Публичные integration inputs — project identity, selected plan list и owner/group
потребителя. Plans, persistent PKI state, fingerprints, certificates, keys и
stores — managed artifacts; их нельзя изменять вручную.

## Проверка на целевом узле ALT Linux

На ALT Linux 11 (p11) пакет `ca-trust` предоставляет `update-ca-trust`.
Каталог якорей совпадает с RED OS. Для последующей проверки сертификатов
командой `openssl verify` нужна утилита `openssl`. В минимальном облачном
образе может быть только библиотека OpenSSL. Проверить состав узла можно
без изменения хранилища.

```sh
cat /etc/os-release
rpm -q ca-trust ca-certificates
command -v update-ca-trust
command -v openssl
ls -ld /etc/pki/ca-trust/source/anchors
```

Если на задаче проверки каталога возникает `ANSIBLE_BECOME_TIMEOUT`
(`waiting for privilege escalation prompt`), Ansible ещё не получил
подтверждения повышения прав. Проверьте с узла выполнения соединение
под той же учётной записью, заменив `user@host` адресом целевого узла.

```sh
ssh -T user@host 'time sudo -k -S -p "[sudo-check] " -u root id -u' </dev/null
```

При беспарольном доступе ожидается `0`. Если нужен пароль, ожидается
запрос `[sudo-check]` и отказ из-за пустого ввода. Пароль в эту команду
передавать не нужно. Если запрос не появляется или ответ задерживается,
проверьте журнал sudo/PAM, разрешение имён и доступность службы учётных
записей. Для проверки с паролем используйте штатный запрос Ansible
`--ask-become-pass` и тот же inventory.

```sh
ansible -i inventory/hosts.yml host -b --ask-become-pass -m ansible.builtin.command -a 'id -u'
```

Вместо `host` укажите имя одного узла из inventory. Результат должен
содержать `0`. Этот тест проверяет повышение прав, не устанавливая CA.
