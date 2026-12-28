"""Task diagnostics and bounded output respecting Ansible's no_log boundary."""

import json
import re


def is_become_timeout(message):
    return bool(re.search(r'\btimeout(?: \([0-9]+s\))? waiting for privilege escalation prompt\b', message))


COMPOSE_FAILURE_SUMMARIES = {
    'APPLICATION_CORE_COMPOSE_PROJECTION_INVALID': 'Не удалось обработать итоговую конфигурацию Compose',
    'APPLICATION_COMPOSE_IDENTITY_INVALID': 'Имя проекта, сервис, контейнер или образ расходится с планом',
    'APPLICATION_COMPOSE_COMMAND_INVALID': 'Команда запуска или entrypoint расходится с планом',
    'APPLICATION_COMPOSE_CONFIGURATION_INVALID': 'Пользователь контейнера или политика перезапуска расходится с планом',
    'APPLICATION_HEALTHCHECK_REQUIRED': 'В Compose отсутствует обязательный healthcheck',
    'APPLICATION_COMPOSE_LABEL_INVALID': 'Метки контейнера расходятся с планом',
    'APPLICATION_COMPOSE_ENVIRONMENT_INVALID': 'Переменные окружения расходятся с планом',
    'APPLICATION_COMPOSE_SECRET_INVALID': 'В конфигурации окружения обнаружено недопустимое секретное значение',
    'APPLICATION_COMPOSE_PORT_INVALID': 'Порты расходятся с планом',
    'APPLICATION_COMPOSE_MOUNT_INVALID': 'Обязательное монтирование отсутствует или настроено неверно',
}


def task_result_output(result, no_log=False, limit=8192):
    """Render the module result without content filtering; censor nested no_log.

    Use the task output byte budget, including an explicit truncation
    marker. JSON escapes control characters so output remains transport-safe.
    """
    if not isinstance(result, dict) or no_log or result.get('_ansible_no_log') or 'censored' in result:
        return ''

    def public(value, depth=0):
        if isinstance(value, dict):
            if value.get('_ansible_no_log') or 'censored' in value:
                return {'censored': 'result hidden by no_log'}
            if depth >= 32:
                return '[truncated: nesting limit]'
            # Keep the actual diagnostic ahead of large invocation/fact data.
            first = ('msg', 'stdout', 'stderr', 'module_stdout', 'module_stderr', 'exception', 'results')
            keys = [key for key in first if key in value] + [key for key in value if key not in first]
            return {key: public(value[key], depth + 1) for key in keys}
        if isinstance(value, (list, tuple)):
            if depth >= 32:
                return '[truncated: nesting limit]'
            return [public(child, depth + 1) for child in value]
        return value

    output = bytearray()
    marker = b' ... [truncated]'
    for chunk in json.JSONEncoder(ensure_ascii=False, default=str).iterencode(public(result)):
        output.extend(chunk.encode('utf-8', errors='replace')[:limit + 1])
        if len(output) > limit:
            return bytes(output[:limit - len(marker)]).decode('utf-8', errors='ignore') + marker.decode('ascii')
    return bytes(output).decode('utf-8')


# Fixed Core vocabulary only; never accept arbitrary uppercase output as a code.
CORE_DIAGNOSTIC_CODES = frozenset(('PROJECT_SNAPSHOT_INPUT_INVALID',
    'APPLICATION_GENERATED_PROFILE_INVALID',
    'APPLICATION_SCRIPT_EXECUTION_FAILED',
    'APPLICATION_SCRIPT_RESULT_INVALID',
    'APPLICATION_KAFKA_SCRAM_READ_FAILED',
    'APPLICATION_VAULT_DOCUMENT_WRITE_FAILED',
    'APPLICATION_ACCOUNT_CALLBACK_INVALID',
    'APPLICATION_ACCOUNT_CAPABILITY_UNSUPPORTED',
    'APPLICATION_ACCOUNT_IDENTITY_CONFLICT',
    'APPLICATION_ACCOUNT_PROVIDER_MISSING',
    'APPLICATION_AGENT_PROFILE_INVALID',
    'APPLICATION_AGENT_TEMPLATE_REQUIRED',
    'APPLICATION_ARTIFACT_LOCK_CONFLICT',
    'APPLICATION_BINDING_REQUIRED',
    'APPLICATION_BINDING_UNKNOWN',
    'APPLICATION_BOOTSTRAP_PROVIDER_INVALID',
    'APPLICATION_BUNDLE_DIGEST_INVALID',
    'APPLICATION_BUNDLE_MANIFEST_INVALID',
    'APPLICATION_BUNDLE_REQUIRED',
    'APPLICATION_COMPOSE_COMMAND_INVALID',
    'APPLICATION_COMPOSE_CONFIGURATION_INVALID',
    'APPLICATION_COMPOSE_ENVIRONMENT_INVALID',
    'APPLICATION_COMPOSE_IDENTITY_INVALID',
    'APPLICATION_COMPOSE_LABEL_INVALID',
    'APPLICATION_COMPOSE_MOUNT_INVALID',
    'APPLICATION_COMPOSE_PORT_INVALID',
    'APPLICATION_COMPOSE_PROJECT_INVALID',
    'APPLICATION_COMPOSE_SECRET_INVALID',
    'APPLICATION_CORE_COMPOSE_PROJECTION_INVALID',
    'APPLICATION_CONFIG_CONTENT_INVALID',
    'APPLICATION_CONFIG_DESTINATION_COLLISION',
    'APPLICATION_CONFIG_NOT_ALLOWLISTED',
    'APPLICATION_CONFIG_SECRET_FORBIDDEN',
    'APPLICATION_CONNECTION_CALLBACK_INVALID',
    'APPLICATION_CONNECTION_INVALID',
    'APPLICATION_DOCKER_ACCOUNT_REQUIRED',
    'APPLICATION_DOCKER_PLACEMENT_INVALID',
    'APPLICATION_ENDPOINT_ADDRESS_INVALID',
    'APPLICATION_ENDPOINT_BACKEND_INVALID',
    'APPLICATION_ENDPOINT_INPUT_INVALID',
    'APPLICATION_ENDPOINT_INVALID',
    'APPLICATION_ENDPOINT_PROBE_INVALID',
    'APPLICATION_ENVIRONMENT_CONFLICT',
    'APPLICATION_EXECUTION_MODEL_MISMATCH',
    'APPLICATION_EXISTING_CREDENTIAL_INVALID',
    'APPLICATION_HEALTHCHECK_REQUIRED',
    'APPLICATION_HOST_CONNECTION_CONFLICT',
    'APPLICATION_HOST_CREDENTIAL_CONFLICT',
    'APPLICATION_HOST_ENDPOINT_CONFLICT',
    'APPLICATION_HOST_RESOURCE_CONFLICT',
    'APPLICATION_HOST_SECRET_BINDING_CONFLICT',
    'APPLICATION_IDENTITY_DUPLICATE',
    'APPLICATION_IDENTITY_INVALID',
    'APPLICATION_IDENTITY_OVERRIDE',
    'APPLICATION_IMAGE_ARCHIVE_AMBIGUOUS',
    'APPLICATION_IMAGE_ARCHIVE_DIGEST_UNPROVEN',
    'APPLICATION_IMAGE_ARCHIVE_INVALID',
    'APPLICATION_IMAGE_ARCHIVE_LAYER_INVALID',
    'APPLICATION_IMAGE_ARCHIVE_MISSING',
    'APPLICATION_IMAGE_ARCHIVE_NOT_LOCKED',
    'APPLICATION_IMAGE_ARCHIVE_PATH_INVALID',
    'APPLICATION_IMAGE_ID_INVALID',
    'APPLICATION_IMAGE_IDENTITY_CONFLICT',
    'APPLICATION_IMAGE_IDENTITY_INVALID',
    'APPLICATION_IMAGE_INPUT_INVALID',
    'APPLICATION_IMAGE_LOCK_INVALID',
    'APPLICATION_IMAGE_NOT_LOCKED',
    'APPLICATION_IMAGE_PLATFORM_INVALID',
    'APPLICATION_IMAGE_PROJECT_INVALID',
    'APPLICATION_IMAGE_REFERENCE_INVALID',
    'APPLICATION_IMAGE_REFERENCE_NOT_BOUND',
    'APPLICATION_IMAGE_SOURCE_INVALID',
    'APPLICATION_INFRASTRUCTURE_BARRIER_REQUIRED',
    'APPLICATION_INPUT_INVALID',
    'APPLICATION_LIBRARIES_APPLY',
    'APPLICATION_LIBRARIES_VERIFY',
    'APPLICATION_LIBRARIES_POST_INSTALL',
    'APPLICATION_POST_INSTALL_ORDER_INVALID',
    'APPLICATION_POST_INSTALL_SCOPE_INVALID',
    'APPLICATION_POST_INSTALL_SECRET_SCOPE_INVALID',
    'APPLICATION_LIBRARY_ORDER_INVALID',
    'APPLICATION_LIBRARY_ORDER_REQUIRED',
    'APPLICATION_LIBRARY_PLACEMENT_MISSING',
    'APPLICATION_LIBRARY_UNKNOWN',
    'APPLICATION_PACKAGE_CHANGED',
    'APPLICATION_PACKAGE_INVALID',
    'APPLICATION_PKI_PROFILE_AMBIGUOUS',
    'APPLICATION_PKI_UNKNOWN',
    'APPLICATION_PLAINTEXT_FORBIDDEN',
    'APPLICATION_PORT_COLLISION',
    'APPLICATION_PRIVATE_IDENTITY_MATERIALIZATION_INVALID',
    'APPLICATION_PROJECT_ID_INVALID',
    'APPLICATION_PROVIDED_CONNECTION_HOST_CONFLICT',
    'APPLICATION_PROVIDED_CONNECTION_INVALID',
    'APPLICATION_PROVIDED_CONNECTION_ORDER_REQUIRED',
    'APPLICATION_PROVIDED_CONNECTION_PROTOCOL_UNSUPPORTED',
    'APPLICATION_PROVIDER_',
    'APPLICATION_PROVIDER_ADMIN_CREDENTIAL_REQUIRED',
    'APPLICATION_PROVIDER_ADMIN_LISTENER_AMBIGUOUS',
    'APPLICATION_PROVIDER_CAPABILITY_UNSUPPORTED',
    'APPLICATION_PROVIDER_CREDENTIAL_INVALID',
    'APPLICATION_PROVIDER_CREDENTIAL_SOURCE_DEFERRED',
    'APPLICATION_PROVIDER_DATABASE_REF_INVALID',
    'APPLICATION_PROVIDER_GRANTS_INVALID',
    'APPLICATION_PROVIDER_HOST_CONFLICT',
    'APPLICATION_PROVIDER_IDENTIFIER_INVALID',
    'APPLICATION_PROVIDER_INPUT_INVALID',
    'APPLICATION_PROVIDER_MEMBERS_INVALID',
    'APPLICATION_PROVIDER_MODE_UNSUPPORTED',
    'APPLICATION_PROVIDER_NAME_CONFLICT',
    'APPLICATION_PROVIDER_PKI_PLAN_REQUIRED',
    'APPLICATION_PROVIDER_REQUIRED',
    'APPLICATION_PROVIDER_RESOURCE_INVALID',
    'APPLICATION_PROVIDER_SECRET_FILE_INVALID',
    'APPLICATION_PROVIDER_USERNAME_ADMIN_CONFLICT',
    'APPLICATION_PROVIDER_USERNAME_FORMAT_INVALID',
    'APPLICATION_PROVIDER_USERNAME_RESERVED',
    'APPLICATION_PROVIDER_USERNAME_TEMPLATE_UNRESOLVED',
    'APPLICATION_PROVISIONER_REQUIRED',
    'APPLICATION_REGISTRY_',
    'APPLICATION_REGISTRY_CONFIG_DIGEST_INVALID',
    'APPLICATION_REGISTRY_MANIFEST_DIGEST_INVALID',
    'APPLICATION_REGISTRY_MANIFEST_INVALID',
    'APPLICATION_REGISTRY_MANIFEST_UNSUPPORTED',
    'APPLICATION_REGISTRY_OPERATION_FAILED',
    'APPLICATION_REGISTRY_REFERENCE_INVALID',
    'APPLICATION_RENDER_NOT_ALLOWLISTED',
    'APPLICATION_RENDER_REQUIRED',
    'APPLICATION_RESOURCE_PROVIDER_INVALID',
    'APPLICATION_RESTORE_DIGEST_INVALID',
    'APPLICATION_RUNTIME_DEFERRED_FEATURE',
    'APPLICATION_RUNTIME_INPUT_INVALID',
    'APPLICATION_RUNTIME_PROJECT_BLOCKED',
    'APPLICATION_SCRIPT_CREDENTIAL_SOURCE_UNSUPPORTED',
    'APPLICATION_SCRIPT_HTTPS_PLACEMENT_REQUIRED',
    'APPLICATION_SCRIPT_ID_CONFLICT',
    'APPLICATION_SCRIPT_REFERENCE_INVALID',
    'APPLICATION_SCRIPT_SECRET_ARGUMENT_FORBIDDEN',
    'APPLICATION_SCRIPT_TARGET_INVALID',
    'APPLICATION_SCRIPT_TARGET_REQUIRED',
    'APPLICATION_SECRET',
    'APPLICATION_SECRET_BINDING_INVALID',
    'APPLICATION_SECRET_REF_CONFLICT',
    'APPLICATION_SECRET_REF_INVALID',
    'APPLICATION_TABLE_CAPABILITY_UNSUPPORTED',
    'APPLICATION_TABLE_PROVIDER_INVALID',
    'APPLICATION_TABLE_RESOURCE_INVALID',
    'APPLICATION_TOPIC_BINDING_INVALID',
    'APPLICATION_TOPIC_PROVIDER_INVALID',
    'APPLICATION_TOPIC_SETTINGS_INVALID',
    'APPLICATION_VAULT_',
    'APPLICATION_VAULT_ADMIN_TOKEN',
    'APPLICATION_VAULT_AGENT_FIELD_INVALID',
    'APPLICATION_VAULT_AUTH_CONFLICT',
    'APPLICATION_VAULT_BINDING_REQUIRED',
    'APPLICATION_VAULT_CA_PLAN_REQUIRED',
    'APPLICATION_VAULT_CONNECTION_AMBIGUOUS',
    'APPLICATION_VAULT_CONNECTION_INVALID',
    'APPLICATION_VAULT_HOST_CONFLICT',
    'APPLICATION_VAULT_INPUT_INVALID',
    'APPLICATION_VAULT_INSTANCE_REQUIRED',
    'APPLICATION_VAULT_PKI_CREDENTIAL_AMBIGUOUS',
    'APPLICATION_VAULT_REFERENCE_INVALID',
    'APPLICATION_VAULT_REQUIRED',
    'APPLICATION_VAULT_SHARED_MOUNT_CONFLICT',
    'APPLICATION_VAULT_SOURCE_AMBIGUOUS',
    'APPLICATION_VAULT_SOURCE_DEFERRED',
    'APPLICATION_VAULT_SOURCE_INVALID',
    'APPLICATION_VAULT_SOURCE_PROVIDER_MISMATCH',
    'KAFKA_CLUSTER_ID_DISCOVERY_CONFLICT',
    'KAFKA_CLUSTER_ID_METADATA_MISMATCH',
    'KAFKA_DIRECTORY_ID_METADATA_MISMATCH',
    'KAFKA_DYNAMIC_QUORUM_UNSUPPORTED',
    'KAFKA_IDENTITY_DISCOVERY_DUPLICATE',
    'KAFKA_IDENTITY_DISCOVERY_INCOMPLETE',
    'KAFKA_IDENTITY_DISCOVERY_REQUIRED',
    'KAFKA_IDENTITY_DISCOVERY_UNKNOWN',
    'KAFKA_IDENTITY_DISCOVERY_UNKNOWN_MEMBER',
    'KAFKA_IDENTITY_MATERIALIZATION_BLOCKED',
    'KAFKA_IDENTITY_MATERIALIZATION_FAILED',
    'PKI_APPLY',
    'PKI_DEFAULTS_INVALID',
    'PKI_LEGACY_PATH_REQUIRED',
    'PKI_REISSUE',
    'PKI_REISSUE_AUTHORITY_CHANGED',
    'PKI_REISSUE_PLAN_STALE',
    'PKI_REISSUE_RECOVERY_MISMATCH',
    'PKI_REISSUE_SCOPE_INVALID',
    'PKI_REISSUE_SCOPE_TOO_LARGE',
    'PKI_REISSUE_STATE_INCOMPLETE',
    'PKI_REISSUE_STATE_UNAVAILABLE',
    'PKI_RESOLUTION_BLOCKED',
    'PKI_RESOLUTION_FAILED',
    'PKI_STORE_PASSWORD',
    'PKI_STORE_PASSWORD_REFERENCE_UNSUPPORTED',
    'PROJECT_SNAPSHOT_INPUT_INVALID',
    'PROJECT_SNAPSHOT_VERSION_UNSUPPORTED',
))


def core_error_code(result):
    if not isinstance(result, dict) or result.get('_ansible_no_log') or 'censored' in result:
        return ''
    for key in ('error_code', 'code', 'msg'):
        value = result.get(key)
        if key == 'msg' and isinstance(value, dict) and isinstance(value.get('code'), str) and value['code'] in CORE_DIAGNOSTIC_CODES:
            return value['code']
        if isinstance(value, str) and value in CORE_DIAGNOSTIC_CODES:
            return value
    return ''


def safe_task_error(result, no_log=False):
    result = result if isinstance(result, dict) else {}
    if no_log or result.get('_ansible_no_log') or 'censored' in result:
        return {'code': 'ANSIBLE_FAILURE_REDACTED', 'summary': 'Ansible task failed; result hidden by no_log'}
    code = core_error_code(result)
    if code:
        summary = 'Core operation failed (' + code + ')'
        if code == 'KAFKA_DYNAMIC_QUORUM_UNSUPPORTED':
            summary = ('Дистрибутив Kafka не поддерживает динамический кворум. '
                       'Для нового кластера выберите quorumMode=static или совместимый дистрибутив.')
        value = result.get('msg')
        if isinstance(value, dict):
            if code == 'APPLICATION_REGISTRY_OPERATION_FAILED':
                summary = 'Ошибка обращения к реестру'
                for field, pattern in (('stage', r'[А-Яа-яЁёA-Za-z0-9 -]{1,160}'),
                                       ('image', r'[a-z0-9][a-zA-Z0-9_./:-]{0,440}(?:@sha256:[0-9a-f]{64})?'),
                                       ('reason', r'[A-Z][A-Z_]{1,63}')):
                    if isinstance(value.get(field), str) and re.fullmatch(pattern, value[field]):
                        summary += '; %s=%s' % (field, value[field])
                for field in ('http_status', 'rc', 'elapsed', 'attempts'):
                    if type(value.get(field)) is int and -1 <= value[field] <= 86400:
                        summary += '; %s=%s' % (field, value[field])
                return {'code': code, 'summary': summary}
            instance = value.get('compose_instance')
            if code in COMPOSE_FAILURE_SUMMARIES and isinstance(instance, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', instance):
                summary = '%s/compose.yml: %s' % (instance, COMPOSE_FAILURE_SUMMARIES[code])
            if code == 'APPLICATION_COMPOSE_ENVIRONMENT_INVALID':
                for field, label in (('env_missing', 'Отсутствуют'), ('env_different', 'Отличаются')):
                    names = value.get(field)
                    if isinstance(names, list):
                        safe_names = [name for name in names[:16] if isinstance(name, str)
                                      and re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', name)]
                        if safe_names:
                            summary += '. %s: %s' % (label, ', '.join(safe_names))
                omitted = value.get('env_omitted')
                if type(omitted) is int and 0 < omitted <= 65535:
                    summary += '. Имена ещё %d переменных не показаны' % omitted
            for key, minimum, maximum in (('rc', -255, 65535), ('step', 0, 65535), ('http_status', 0, 599), ('curl_exit', 0, 255), ('partial_count', 0, 65535), ('elapsed_ms', 0, 86400000)):
                item = value.get(key)
                if type(item) is int and minimum <= item <= maximum:
                    summary += '; %s=%d' % (key, item)
            reason = value.get('reason')
            if isinstance(reason, str) and reason in ('TLS', 'AUTHENTICATION', 'AUTHORIZATION', 'TIMEOUT', 'CONNECTION', 'PARTIAL_METADATA', 'CLI_FAILURE'):
                summary += '; reason=' + reason
        return {'code': code, 'summary': summary}
    children = result.get('results')
    if isinstance(children, list):
        for child in children[:256]:
            if not isinstance(child, dict) or not (child.get('failed') or child.get('unreachable')):
                continue
            # One bounded loop level; never descend through arbitrary payload trees.
            nested = safe_task_error({key: value for key, value in child.items() if key != 'results'})
            if nested['code'] != 'ANSIBLE_TASK_FAILED':
                return nested
    message = ' '.join(result[key][:8192] for key in ('msg', 'stderr', 'module_stderr')
                       if isinstance(result.get(key), str)).lower()
    code, summary = 'ANSIBLE_TASK_FAILED', 'Ansible task failed'
    for candidate, description, phrases in (
        ('ANSIBLE_TLS_HOSTNAME_MISMATCH', 'Имя или IP-адрес узла не совпадает с сертификатом TLS',
         ('hostname mismatch', 'ip address mismatch', 'certificate is not valid for')),
        ('ANSIBLE_TLS_CERTIFICATE_EXPIRED', 'Срок действия сертификата TLS истёк',
         ('certificate has expired', 'certificate expired')),
        ('ANSIBLE_TLS_CERTIFICATE_NOT_YET_VALID', 'Сертификат TLS ещё не вступил в силу',
         ('certificate is not yet valid',)),
        ('ANSIBLE_TLS_CA_UNTRUSTED', 'Не удалось проверить цепочку TLS по выбранному CA',
         ('unable to get local issuer certificate', 'unable to verify the first certificate', 'self-signed certificate', 'self signed certificate')),
        ('ANSIBLE_TLS_CA_FILE_INVALID', 'Файл CA отсутствует, недоступен или не содержит корректный сертификат',
         ('ca_path option must be a valid file', 'no certificate or crl found', 'no_certificate_or_crl_found', 'pem lib')),
        ('ANSIBLE_TLS_HANDSHAKE_FAILED', 'Не удалось установить TLS-соединение',
         ('wrong_version_number', 'alert protocol version', 'alert handshake failure', 'sslv3_alert_handshake_failure', 'eof occurred in violation of protocol')),
        ('ANSIBLE_CONNECTION_REFUSED', 'Узел отклонил соединение: API-порт не принимает подключения',
         ('connection refused', 'actively refused')),
        ('ANSIBLE_DNS_RESOLUTION_FAILED', 'Не удалось разрешить DNS-имя узла',
         ('name or service not known', 'temporary failure in name resolution', 'getaddrinfo failed', 'nodename nor servname provided')),
        ('ANSIBLE_NETWORK_UNREACHABLE', 'Узел или сеть недоступны',
         ('network is unreachable', 'no route to host')),
        ('ANSIBLE_UNDEFINED_VARIABLE', 'Undefined Ansible variable or attribute', ('is undefined', 'has no attribute', 'undefined variable')),
        ('ANSIBLE_BECOME_TIMEOUT', 'Истекло время ожидания повышения прав. Проверьте доступность sudo и настройки учётной записи на узле.', ()),
        ('ANSIBLE_BECOME_FAILED', 'Privilege escalation requires valid credentials', ('missing sudo password', 'incorrect sudo password', 'sudo: a password is required')),
        ('ANSIBLE_SSH_AUTH_FAILED', 'SSH authentication failed', ('permission denied (publickey', 'permission denied (password')),
        ('ANSIBLE_CONNECTION_TIMEOUT', 'Превышено время ожидания соединения или ответа API', ('timed out', 'connection timeout', 'read timeout')),
        ('ANSIBLE_CONNECTION_LOST', 'Connection closed or reset', ('connection reset by peer', 'connection closed by remote host', 'broken pipe')),
        ('ANSIBLE_FILESYSTEM_FULL', 'Filesystem has no free space', ('no space left on device',)),
        ('ANSIBLE_FILESYSTEM_READ_ONLY', 'Filesystem is read-only', ('read-only file system',)),
        ('ANSIBLE_PERMISSION_DENIED', 'Filesystem or operation permission denied', ('permission denied', 'operation not permitted')),
        ('ANSIBLE_FILE_NOT_FOUND', 'Required file or executable not found', ('no such file or directory', 'could not find or access')),
        ('ANSIBLE_TLS_VERIFY_FAILED', 'TLS certificate verification failed', ('certificate verify failed', 'certificate verification failed')),
    ):
        if (any(phrase in message for phrase in phrases) or
                (candidate == 'ANSIBLE_BECOME_TIMEOUT' and is_become_timeout(message)) or
                (candidate == 'ANSIBLE_TLS_HOSTNAME_MISMATCH' and 'hostname ' in message and
                 ("doesn't match" in message or 'does not match' in message))):
            code, summary = candidate, description
            break
    else:
        if result.get('unreachable') is True:
            code, summary = 'ANSIBLE_HOST_UNREACHABLE', 'Ansible target host is unreachable'
        elif isinstance(result.get('assertion'), str):
            code, summary = 'ANSIBLE_ASSERTION_FAILED', 'Ansible assertion failed'
        elif type(result.get('status')) is int and -1 <= result['status'] <= 599:
            code = 'ANSIBLE_HTTP_REQUEST_FAILED'
            summary = ('API вернул неожиданный HTTP-статус' if result['status'] >= 100
                       else 'HTTP-запрос не получил ответа; подробности ошибки не распознаны')
    # Numeric exit/status codes are useful without exposing command/output values.
    for key, label in (('rc', 'exit code'), ('status', 'HTTP status')):
        value = result.get(key)
        if type(value) is int and -255 <= value <= 65535:
            summary += '; %s %d' % (label, value)
    return {'code': code, 'summary': summary}
