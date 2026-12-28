"""Only fixed labels and reasons may cross the ACL task's no_log boundary."""
import builtins
import errno
import os


STAGES = {
    'inputs': 'проверка параметров', 'lock': 'блокировка экземпляра',
    'inspect': 'проверка файла', 'read': 'чтение ACL', 'validate': 'проверка ACL',
    'compose': 'формирование ACL', 'create': 'создание временного файла',
    'write': 'запись ACL', 'sync': 'синхронизация файла', 'replace': 'замена файла ACL',
    'cleanup': 'удаление временного файла', 'unlock': 'снятие блокировки',
}

REASONS = {
    'REDIS_ACL_USERNAME_INVALID': 'Недопустимое имя администратора.',
    'REDIS_APPLICATION_PATH_UNSAFE': 'Проверьте владельца и права каталога и файла блокировки, исключите символьные ссылки.',
    'REDIS_APPLICATION_LOCK_TIMEOUT': 'Истекло время ожидания блокировки экземпляра.',
    'REDIS_ACL_PATH_UNSAFE': 'Проверьте тип, владельца, права, размер и число ссылок файла ACL.',
    'REDIS_ACL_CONTENT_INVALID': 'Существующий файл ACL содержит недопустимые правила.',
    'REDIS_ACL_STATE_MIGRATION_REQUIRED': 'Сохранённые права или учётные данные администратора требуют миграции.',
    'REDIS_ACL_PERMISSION_DENIED': 'ОС отказала в доступе к каталогу, блокировке или файлу ACL.',
    'REDIS_ACL_PATH_MISSING': 'Каталог или файл ACL недоступен по указанному пути.',
    'REDIS_ACL_READ_ONLY': 'Файловая система доступна только для чтения.',
    'REDIS_ACL_DISK_FULL': 'Не хватает места или исчерпана дисковая квота.',
    'REDIS_ACL_OPERATION_FAILED': 'Модуль не смог обработать или записать файл ACL.',
    'REDIS_ACL_BECOME_TIMEOUT': 'Истекло время ожидания sudo при переходе к пользователю службы.',
    'REDIS_ACL_BECOME_FAILED': 'Проверьте права sudo для запуска от имени пользователя службы и пароль sudo.',
    'REDIS_ACL_TEMP_PERMISSIONS': 'Ansible не смог предоставить пользователю службы доступ к временным файлам.',
    'REDIS_ACL_SECRET_LOOKUP': 'Узел выполнения не смог прочитать защищённый файл пароля.',
    'REDIS_ACL_INPUT_INVALID': 'Не удалось разрешить переменные задачи. Проверьте привязку учётных данных.',
    'REDIS_ACL_MODULE_FAILED': 'Проверьте запуск модуля Ansible и зависимости Python на узле.',
    'REDIS_ACL_PREPARE_FAILED': 'Причину подготовки ACL определить не удалось. Исходный вывод скрыт.',
}


def _reason(row):
    message = row.get('msg')
    if isinstance(message, str) and message in REASONS:
        return message
    text = ' '.join(row[key][:8192] for key in ('msg', 'stderr', 'module_stderr')
                    if isinstance(row.get(key), str)).lower()
    for code, patterns in (
        ('REDIS_ACL_TEMP_PERMISSIONS', ('failed to set permissions on the temporary files',)),
        ('REDIS_ACL_BECOME_TIMEOUT', ('waiting for privilege escalation prompt',)),
        ('REDIS_ACL_BECOME_FAILED', ('sudo:', 'sudo password', 'not in the sudoers', 'not allowed to execute',
                                     'privilege escalation failed')),
        ('REDIS_ACL_SECRET_LOOKUP', ('file lookup', "'file' lookup", 'lookup plugin', 'could not locate file')),
        ('REDIS_ACL_INPUT_INVALID', ('undefined variable', 'is undefined', 'has no attribute')),
        ('REDIS_ACL_MODULE_FAILED', ('module failure', 'modulenotfounderror', 'failed to import')),
    ):
        if any(pattern in text for pattern in patterns):
            return code
    return 'REDIS_ACL_PREPARE_FAILED'


def _details(row):
    # Never parse numbers, paths or class names from free-form Ansible output.
    fields = []
    stage = row.get('acl_stage')
    if isinstance(stage, str) and stage in STAGES:
        fields.append('этап — ' + STAGES[stage])
    name = row.get('acl_exception')
    if isinstance(name, str):
        cls = vars(builtins).get(name)
        if isinstance(cls, type) and issubclass(cls, Exception):
            fields.append(cls.__name__)
        elif name == 'ACLFailure':
            fields.append('ACLFailure')
        else:
            fields.append('Exception')
    number = row.get('acl_errno')
    if type(number) is int and 1 <= number <= 4095:
        fields.append(f'errno={number}')
        if number in errno.errorcode:
            fields.append(errno.errorcode[number] + ' (' + os.strerror(number) + ')')
    rc = row.get('rc')
    if type(rc) is int and -127 <= rc <= 255:
        fields.append(f'rc={rc}')
    return ' ' + ', '.join(fields) + '.' if fields else ''


def acl_prepare_failure(result):
    result = result if isinstance(result, dict) else {}
    rows = result.get('results')
    failed = [row for row in rows if isinstance(row, dict) and row.get('failed')] if isinstance(rows, list) else []
    messages = []
    for row in (failed or [result])[:2]:
        label = 'Redis' if row.get('item') == 'redis' else 'Sentinel' if row.get('item') == 'sentinel' else 'Redis/Sentinel'
        code = _reason(row)
        messages.append(f'{label} [{code}] {REASONS[code]}' + _details(row))
    return ' '.join(messages)


class FilterModule:
    def filters(self):
        return {'acl_prepare_failure': acl_prepare_failure}
