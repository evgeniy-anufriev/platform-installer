# Standalone Ansible Core

## Каталоги узла выполнения

Для запуска через инсталлер укажите в `config/application.yml` пути на Linux-узле выполнения.
Если секцию пропустить, действуют прежние значения.

```yaml
executionNode:
  temporaryRoot: /var/tmp
  dataRoot: /var/lib/platform-installer
```

В `temporaryRoot` инсталлер загружает bundle, архив образов и файлы проекта.
В `dataRoot/runtime` хранятся версии runtime с распакованными образами, в
`dataRoot/execution` — состояние запусков, ключи и данные PKI. Во время подготовки
нужно место одновременно для архива и распакованных файлов. Учитывайте предыдущие
версии runtime. На узле с tmpfs в `/tmp` размер архива ограничен также доступной памятью.

Пример для отдельного диска — `temporaryRoot: /data/installer-tmp` и
`dataRoot: /data/platform-installer`. Используйте непересекающиеся абсолютные пути
без пробелов, символических ссылок и завершающего слеша. При проверке узла
инсталлер только читает сведения о каталогах. Если временного каталога нет,
свободное место определяется по ближайшему существующему родителю.

После подтверждения подготовки инсталлер создаёт недостающие родительские
каталоги для технического пользователя SSH с правами `0755`. Новый временный
каталог получает права `1777`, новый каталог данных — `0750`. Оба принадлежат
root. Владельцы и права уже существующих настроенных каталогов и их родителей
сохраняются. Временный каталог должен иметь режим `1777`, каталог данных и
родительские каталоги должны запрещать запись группе и остальным.
Если вы планируете использовать отдельный диск, смонтируйте его до подготовки.

При обновлении подготовленного узла с установленными зависимостями инсталлер
сначала передаёт основную часть бандла. Если в активной и новой версиях совпадают
метаданные `offline-images.tar.gz` и записи TAR в манифестах, инсталлер создаёт
жёсткие ссылки на распакованные файлы активной версии. Архив остаётся в локальном
бандле для обычной доставки при отсутствии файлов, несовпадении метаданных или
недоступности жёстких ссылок. При установке зависимостей и для старых сценариев
подготовки сохраняется обычная доставка. Содержимое TAR повторно не хешируется,
поэтому повреждения без изменения размера могут остаться незамеченными.
Распакованные образы нельзя редактировать на месте — у версий общие данные.
Владельцы этих каталогов и их родителей могут подменять вложенные каталоги.
Используйте только пути, владельцам которых доверяете выполнение кода с правами root.
Для внутренних каталогов runtime и файлов с секретами проверки владельца сохраняются.

Используйте обновлённый инсталлер и bundle с обновлённым Core. После изменения
путей перезапустите инсталлер и подготовьте узел. Автоматического переноса старых
данных нет. Перед сменой `dataRoot` на действующем узле сохраните состояние,
включая ключи и PKI. Настройки временных каталогов целевых Docker-узлов независимы.

PKI wildcard SANs and endpoint wildcard DNS records have independent policies.
`platform_pki_policy_defaults.sanPolicy.includeEndpointWildcard` defaults to
`true`: certificates include `*.domain` for their resolved endpoint groups even
when `endpointGroups.<id>.address.wildcard` is `false`. A certificate profile
may explicitly set `sanPolicy.includeEndpointWildcard: false` to disable these
SANs. The endpoint flag controls DNS wildcard publication only.

## Ansible task names

Operator-visible play, task, block and handler names use Russian action nouns:
«Проверка наличия каталога», «Создание учётной записи», «Перезапуск PostgreSQL».
Use the concrete object and only conditions that distinguish the action or a
required safety check. The same rule applies to compound stage titles:
«Этап A — подготовка и проверка конфигураций».

Describe the actual operation: assertions are «Проверка», service restarts are
«Перезапуск», service configuration reloads are «Перечитывание конфигурации»,
and systemd `daemon_reload` is «Перечитывание unit-файлов systemd». Prefer
«Подготовка файлов», «Формирование конфигурации», «Расчёт параметров» and
«Защищённый каталог» over literal translations such as «материализация байтов»,
«отрисовка», «разрешение параметров» and «частный каталог». Retain precise
technical terms, including Kafka topics/partitions, TLS, PKI, ACL and principal.
Keep `notify`, `listen`, failed-task comparisons and test selectors synchronized
when renaming a task or handler; resource names and execution logic are unchanged.

## Product contract

Ansible Core must be installable and usable without Platform Installer. A Linux operator must be able to take a portable Ansible project and offline bundle and run the complete lifecycle with standard `ansible-playbook` commands.

The lifecycle is:

```text
inspect -> validate -> plan -> apply -> verify -> result
```

`apply` requires an exact validated plan fingerprint or generates and confirms it within one controlled standalone session. It may not silently execute a different intent.

Owner decision 2026-10-26: ordinary infrastructure service `verify` is a
read-only health check, analogous to application readiness. It checks the
configured protocol, TLS trust and authentication where enabled, and required
cluster participants/quorum. File/configuration drift and resource/ACL audits
belong to Apply reconciliation or explicit provider diagnostics, not ordinary
service Verify. `pki-resolve.yml` reconstructs the runtime PKI projection without
auditing target files; explicit `pki-verify.yml` remains available. This does not
change target-free project validation or explicit application-provider Verify.
BIND retains its configuration checks. HAProxy service Verify checks the active
unit and the public and statistics TCP listeners. Docker checks the user unit,
the Unix socket and the published mTLS API. Redis and Sentinel check TLS
authentication and replication health, including Sentinel quorum and agreement
on the current master in HA mode. ClickHouse uses authenticated HTTPS SQL and
in HA checks Keeper leadership and a synchronized majority through mTLS.
Kafka uses KRaft and broker registration diagnostics, and checks Schema
Registry HTTPS readiness when enabled.

Service entrypoints use `playbooks/validate-infrastructure.yml` for their
infrastructure prerequisites. It shares input preparation and the existing
validator with full `validate.yml`, but does not resolve application packages
or consume application findings. Its default artifact is
`infrastructure-validation-result.json`. It is not full Project Verify and
never authorizes a plan or Start; the full project Validate/Plan admission is
unchanged. Both native inventory and compatibility metadata keep the same
precedence/conflict checks. Full and infrastructure validation results remain
separate even when invoked in one Ansible process.

Infrastructure endpoint publication resolves the selected service directly;
it does not pre-resolve all application packages. Full HAProxy reconciliation
and mixed/application partial scopes still resolve application sources. No
empty marker is published that could suppress a later application fallback.
Endpoint publication remains after provider readiness and before consumers.

A service action uses one Ansible process. The public action targets cover
the union of service placements and the selected endpoint providers. In the
private operation, `targets` and `roleVariablesByHost` remain service-only.
Optional `integrationTargets` names matching HAProxy hosts and, for Apply,
primary BIND hosts for the source zone. The controller admits their union to
`--limit`. The placement preflight checks both sets against inventory before
mutation and creates the transient `platform_service_targets` group. Service
plays, RPM installation and per-service PKI delivery use this group. Provider
hooks retain the full inventory and use their own placement selection.
Endpoint packages must start with the placement check, use scoped source
plays and finish with the endpoint hook in both entrypoints. Verify sets
`platform_endpoint_verify_only` and `platform_placement_verify_only`.
Legacy packages with broad source plays must migrate before the controller
can include provider hosts.

For direct Vault or ClickHouse runs, specify the deployment ID and exact
limit. With Vault on node3, HAProxy on node1 and node2 and no managed DNS,
the following commands check placement only. Substitute the ClickHouse
playbook path and deployment ID for ClickHouse. Include matching BIND
primaries in the Apply limit only.

```bash
ansible-playbook -i "$inventory" services/vault/playbooks/apply.yml -e platform_execution_service_deployment=vault-main --limit localhost:node1:node2:node3 --tags platform_check_placement
ansible-playbook -i "$inventory" services/vault/playbooks/verify.yml -e platform_execution_service_deployment=vault-main --limit localhost:node1:node2:node3 --tags platform_check_placement
```

Artifact source probing batches requirement names in one node-local DNF query;
each requirement still passes the original exact name/version/architecture/OS
filter and repository-then-offline policy. A failed batch retains per-name
queries. It neither enables repositories nor caches source decisions across runs.

## Proposed distribution layout

```text
platform-ansible-core/
  ansible_collections/platform/installer/
    plugins/
      callback/
      inventory/
      modules/
    roles/
      common_prerequisites/
      target_preparation/
      <production-service>/
    playbooks/
      discover.yml
      plan.yml
      deploy.yml
      verify.yml
  catalog/
    services/<type>/manifest.yml
    services/<type>/schema.json
    compatibility/
  schemas/
    project-v1.schema.json
    plan-v1.schema.json
    event-v1.schema.json
    result-v1.schema.json
  artifacts/
    manifest.yml
  examples/
  docs/
```

This is a design target, not yet an implemented tree. Packaging may refine it without changing contracts.

## Service package

Each service type is a cohesive, versioned package:

- manifest with identity, modes and capabilities;
- configuration schema and safe defaults;
- topology constraints;
- declared listeners and dependency kinds;
- role entry points;
- validation and verification contract;
- offline artifacts and compatibility declarations;
- standalone fixtures and integration tests.

A service manifest describes capability, not project intent. A project can instantiate the service type zero, one or many times.

## Role contract

For universal bundles the catalog carries compiled ALT alternatives in
`x-targetProfiles` keyed by branch. The baseline applies to RED OS. The
opaque plan requirement ID is `deployment:profile:requirementId` for these
entries. Logical role IDs and the artifact identity fields remain unchanged.
After approval Core reads the OS identity and architecture of selected service
hosts before the first operation. Each host receives its matching source map.
The package gate checks the observed OS and branch again before resolving a
source. An unsupported profile, unreachable host or mixed profile within a
uniform cluster fails the run. Verify-only uses the bound catalog without
reconstructing installation permissions.

`platform.core.resolve_application_libraries` is the A1 controller-only library
resolver. Project snapshot/validate entrypoints call it only when application
deployments are declared. It loads validated library defaults into independent
Ansible namespaces. The existing controller action uses native Ansible Templar
and merge_hash (recursive dictionaries, list replacement); inventory precedence
remains Ansible's, without a second template engine. Placements are grouped by
library/slot, with independent host contexts and scoped failures. Within one
instance calculation, scalar templates may share a result only for equal,
fully literal typed resolver-owned inputs. Unknown aliases, unresolved nested
inputs, filters/tests and lookups keep fresh native rendering. This private
memo exists only during that calculation; plan freshness/fingerprints and the
separate qualified resolution cache are unchanged. Package templates are trusted
operator-authored executable inputs. A1 validates/fingerprints their closure and
resolves defaults, but does not render runtime Compose/config files or execute
application tasks. See [standalone fixture](../examples/valid/application-libraries/README.md).

A2 adds explicit standalone `applications/apply.yml` and
`applications/verify.yml` entrypoints. They reuse that resolver and the
selected rootless Docker account; template rendering remains native Ansible.
Application orchestration lives under `ansible-core/playbooks/applications/`:
the top-level Apply/Verify/post-install entrypoints, `images/` for preparation,
`stages/` for imported playbooks and `tasks/` for included task lists. See the
[workflow layout and standalone invocation](../ansible-core/playbooks/applications/README.md).
These paths replace the former root-level `application-*.yml` files; ordinary
inventory and the Core/Go protocol are unchanged.
All selected placements pass preflight before materialization. Each library/host
has a shared `.env` and base Compose; per-instance Compose/config files use
validated package render descriptors. Source configs are read once on the Execution
Node with their SHA-256 computed from the returned bytes; final symlinks,
nonregular files and observed in-read mutations are rejected. Source content stays
under `no_log` and passes the existing secret-content validation. Overlap checks
compare unique paths of other libraries on the same host, preserving case.
When provider callbacks and Vault delivery unblock consumers, the first pending
consumer without archives prepares all currently eligible non-archive placements
for its library on that host. Compose validation still runs per project. Activation
stays in startup order, with separate readiness checks per container and script
barriers across hosts. Prepared instances without hooks or provider work go
directly to activation.
Apply uses native Compose and a generated
config-digest ownership label to recover an interrupted configuration activation.
If ordinary Compose startup fails, Ansible handles the failure with `rescue`
and makes one `up --force-recreate` attempt for that exact instance. Both attempts
disable pulls, builds and dependency startup. Failed recreation stops Apply;
successful startup continues through the existing readiness check. Persistent
volumes and bind-mounted data are not removed.
Apply readiness and Verify inspect each named container separately for Running
and the configured healthcheck. Readiness does not compare the image ID or
owner labels. Apply still checks ownership before modifying an existing container.
Verify does not inspect file/config digests or Compose hashes, and its
standalone entrypoint skips target/source preflight. It never starts or loads
containers. A3/A4 add PostgreSQL library resources/accounts, protected Vault
secret publication and container Agent/PKI materialization. A5 extends the same
provider jobs with Redis/Sentinel ACLs and ClickHouse databases/accounts.
Library Verify checks Running/configured healthcheck and endpoint availability.
It does not repeat provider resource/account/ACL or Vault AppRole/secret checks.
Apply retains its
preflight/provider checks; container activation does not repeat AppRole login
and secret reads after readiness. The runtime role's
`application_runtime_verify_vault` defaults to true for direct Verify use;
container activation and the library Verify entrypoint set it to false. Explicit standalone provider
Verify tasks remain available for resource audits.
Kafka library topic/account hooks run only in Apply, without a preceding Kafka
live preflight or observation cache. Metadata, application authentication and
ACL inventory are checked before instance credential publication and startup;
conflicts may be detected after library resources have already been created.
Kafka account Apply and explicit provider Verify consume the existing
deployment-level provider jobs: one shared SCRAM metadata read and ACL list,
with exact principal/resource selection and separate per-account authentication.
Library target preflight selects image sources per placement; its final
Execution Node barrier verifies each unique full selected offline archive record
once before Vault/provider mutations. Existing manifest/component/digest/size/
symlink checks remain, repository-selected fallback bytes are not read, direct
role preflight still validates immediately by default, and target archive copies
remain independently checked before Docker load. No cross-run verification cache.
ClickHouse capability `service.clickhouse.table` adds file-only library table specs
to every selected database job. Ansible owns merge/rendering; the existing protected
native module checks metadata, creates missing tables and verifies all members.
Database ownership is persisted before table writes so partial creation can retry.
See [file-only table contract](project-contract.md#file-only-clickhouse-base-tables).

The package script role resolves each invocation's job, timeout, arguments,
environment, file delivery plan and selected file references once. Placement scripts use the
existing host-local phase dispatch with common ordered keys, so different
arguments do not serialize hosts. Direct calls bind a private include-loop
variable for that invocation. Neither path reads secret contents during binding. Controller and target
preparation use the same execution and cleanup tasks. A script failure is
reported with its original status, step and masked output before the always
section removes the temporary inputs.

The SZI stage introduces a generic package script runner. The package declares
phase, placement, file, nonsecret argv and runtime secret references; Core
resolves those references without product-specific branches. Ansible copies
the allowlisted script to the target, stages mode-0600 secret files for the
selected account, executes exact argv with a timeout, validates a small JSON
result and removes transient secrets. Source inputs need only be readable,
nonempty files; no size, runtime-root, symlink, ownership or mode guards apply
to them. The target copies still use private permissions and no-log tasks.
Docker and Keycloak commands live in the
Keycloak package scripts. Application Apply completes shared providers first,
then runs materialization, image delivery, before-start scripts, activation,
after-ready scripts and Verify for each library in its explicit plan order.
New installation plans do not append a separate global application Verify
operation. They proceed from library Apply (including per-library health checks)
to optional post-install actions. Saved Apply/Verify manifests and the explicit
standalone Verify playbook remain supported.
The check at each library boundary calls `verify_container`: exact image/labels,
Running and configured healthcheck only. It does not repeat configuration-tree
or Vault identity/AppRole/secret-read checks. The standalone Verify entrypoint
retains its existing behavior.
Within a library, selected slots run by optional package `start_priority`
(default 100), then instance ID; each instance finishes its after-ready phase
before the next starts.
Direct multi-library Apply also requires an explicit order. PostgreSQL's
managed `restore_on_create` is part of the existing provider stage.

Invocation `platform_application_skip_libraries` selects library instance IDs
to omit from installation while preserving their provider definitions. Planned
execution supplies the same derived `platform_application_execution_scope` and
checks it against fresh native resolution. Resource/account and Vault write jobs,
runtime materialization, images and Verify contain only installed consumers.
Provider callbacks use minimal script contexts without Docker preflight.
At a skipped provider's library boundary the existing ordered integration and
account batches execute, followed by ordinary dependent Vault/Agent delivery.
Package v1alpha2 `integration_apply` hooks run on their declaring placements
before the next library, through the unchanged generic script runner.

Kafka library resources reuse these stages with capability `service.kafka.topic`.
Core projects topic defaults from the selected deployment's mode and broker members;
the Kafka role uses builtin command/template/assert tasks and its installed CLI.
Kafka topic/account preflight is omitted from the standard library pipeline.
Apply reads each declared topic batch once and its
effective configs once, then creates only missing managed topics. Successful creation does not trigger another describe/config read; CLI errors still fail Apply. ACL inventory is read once per deployment invocation. Missing ACL writes are grouped per account only for identical resource types, patterns and missing operations; resources are passed as repeated CLI selectors. A failed group stops Apply; a subsequent Apply reads fresh state and resumes the remaining delta. This batching is not atomic. Existing
resources and explicit provider Verify are read-only. Mismatching counts or
requested effective properties fail without altering topics. Temporary client
properties use mode 0600 and always cleanup; raw CLI output is suppressed and
separate diagnostics expose only provider/topic, address, timeout and safe codes.
See [topic contract](project-contract.md#kafka-topic-resources) and
[plan](work/application-libraries/kafka-topics-plan.md).

Library `resource_defaults.kafka.topics` supplies parameters for explicitly
selected resource IDs before RF/minISR calculation. Standard resolver tasks
merge package/instance/resource values and bind `application_topics.<alias>.<role>`
before application parameters/ENV expand. The same normalized resources feed
provider jobs. Named role maps and legacy list bindings keep their corresponding
snapshot/runtime shapes; missing/cleared/wrong-provider roles cannot execute.
Logical resource IDs let shared applications consume each library's physical
names. See [role/default plan](work/application-libraries/topic-role-bindings-plan.md).

Package-declared PostgreSQL/ClickHouse database defaults also select effective
library resources through an unambiguous declared connection binding. Explicit
resource overrides win; ordinary Ansible still evaluates database parameters.
No generated selection/name is written back into desired state.
Application setting/template failures become APPLICATION_INPUT_INVALID project
findings, scoped to the library/application/placement, through ordinary
block/rescue and the shared snapshot_input_message formatter. Resolution continues
and returns a PARTIAL snapshot with BLOCKED validation, preserving infrastructure
configuration. A missing application row is accepted only with its matching
scoped finding; unexplained missing/duplicate rows and changed package identity
remain technical failures. AdapterError is reserved for a failed Core operation.
Raw exceptions, settings and secrets remain private under no_log; UI uses its
existing project findings renderer and INVALID verification status.

Each library resource scope precedes logical instance account/grant scopes and
Vault publication. HA ClickHouse user/grant writes use one ON CLUSTER default
batch per logical instance, followed by per-server result/login verification.
Shared protected credential files use `platform_application_secret_root`; the
old PostgreSQL root is accepted at standalone Core entrypoints as a compatibility
alias, and conflicting nonempty roots fail. See
[A5 plan/evidence](work/application-libraries/milestones/a5/evidence/a5-test-journal.md),
[runtime fixture](../examples/valid/application-runtime/README.md) and
[A2 evidence](work/application-libraries/milestones/a2/evidence/a2-test-journal.md).

The account-access extension reuses these provider hooks. PostgreSQL's optional
databaseAccess policy batches grants/default privileges within each owned DB;
removed access stays in the hook's bounded reconciliation scope. An explicit
grant-policy switch is normalized after ordinary Ansible combine; no Go/UI
precedence resolver is added. Object owner authority is preserved when the
operator assigns ownership to the application account. ClickHouse managed
SELECT/INSERT/CREATE TABLE deltas are reconciled only for the witnessed account and its
library's witnessed managed DBs; cluster revokes/grants share the existing native
batch and per-server verification. Verify performs no grants or probe DDL.
The [canonical project contract](project-contract.md#application-account-database-access)
defines authority and compatibility; capability gating prevents stale runtimes
from silently ignoring the new PostgreSQL policy.

Public HTTPS endpoint verification retains its DNS, TLS and expected-status
policy, with bounded request retries after provider updates. Only the address,
expected/actual status, timeout and closed reason enter the existing HTTP
diagnostic event. Raw responses, headers, cookies and bodies remain private;
the Ansible display additionally reports attempts and omits URL query/fragment.

A7 adds target-free application descriptions to the existing machine plan and
runtime-secret descriptor entrypoints. Nonempty libraries use plan v1alpha4 and
descriptor v1alpha3; empty libraries preserve the infrastructure versions.
Requirements contain immutable image identities, policy and public secret refs;
repository probes and concrete image source selection remain execution-time.
Closed application operation descriptors select the existing standalone
Apply/Verify playbooks. New plans emit only application Apply after the required
infrastructure Verify prefix; the Verify descriptor remains for saved plans and
manual checks. Old planning-request consumers explicitly reject
application-aware plans; the new request/capability versions are opt-in.
See the [A7 technical plan](work/application-libraries/milestones/a7/a7-technical-plan.md)
and [contract versions](../contracts/README.md).

Production roles must also work with conventional manual inventory and variables:

```text
manual inventory + group_vars/host_vars -> role
portable project -> resolver -> ordinary resolved role variables -> same role
```

Rules:

- service-prefixed variables;
- required inputs asserted early;
- no Installer database IDs or DTOs;
- deterministic templates;
- OS mappings isolated from generic orchestration;
- idempotent second execution;
- handlers only on meaningful change;
- no undeclared network downloads;
- `no_log` and restrictive temporary files for sensitive operations;
- safe structured failure plus retained sanitized stdout/stderr.

## Shared service projection

Service Apply and Verify receive `platform_resolved_services`, keyed by deployment ID.
Core computes it once from the same configuration, catalog and placement inputs
as the plan, including deployments skipped for installation. The private
`resolvedServices` field is bound to the plan and execution manifest. The
controller writes one run-local `resolved-services.json` (0600) and passes it
as an extra variables file to service operations only. Legacy manifests without
the field do not load a file. For a standalone service entrypoint, the existing
placement task calls the Core lookup once and shares the public map as a
non-cacheable fact across the play. It reads the common desired state from
localhost and placements from all platform_targets, including hosts outside
the operation limit. An explicit map (including an empty one) takes precedence.
Controller-scoped operations never recompute the map, including legacy plans.
The lookup uses the configured catalog or the release catalog. In a source
checkout without a catalog it compiles the referenced packages in memory.
Separate ansible-playbook processes recompute independently. This projection
does not supply RPM authority, role overrides or any private execution inputs.

Each entry contains `serviceType`, `mode` when available, `capabilities`,
`hosts.<hostId>.address`, `configuration`, `members.<memberId>.host`,
`members.<memberId>.configuration` and optional `endpoint.fqdn`.
The allowlist covers integer ports (`port`, `clusterPort`, `redisPort`,
`sentinelPort`, `nativePort`, `httpPort`, `httpsPort`), `nodeId`,
`replicationFactor`, `listeners.<name>.port`, `dataRoot` and `dataDirectory`.
Unknown settings, credentials, raw inventory, expressions and unresolved
values are excluded. Declared directory projections reuse the preview path
calculation. A shared default requires one consistent root across placements.
This view does not change role precedence, execution order or SSH scope.

```yaml
platform_resolved_services:
  qa-disk:
    serviceType: disk-stats
    mode: standalone
    capabilities: [service.metrics.prometheus]
    configuration: {port: 19201}
    hosts:
      node1: {address: 192.0.2.1}
    members: {}
```

## Project input and resolved projections

The target-free service-configuration preview renders Docker's ordinary
`accountName` and `dataRoot` role-default expressions through native Ansible
templating, including the project name prefix. Explicit configuration values
retain precedence. Only the two declared ordinary fields and the prefix enter
this presentation calculation; lookups are disabled and authored expressions
remain deferred. No secret, desired-state write or execution permission is
introduced. The same projection runs for fresh and cached desired resolutions.

For Kafka members without an explicit `nodeId` or role default, Core uses the
terminal numeric suffix of the member ID (`kafka-1` -> 1, `kafka-12` -> 12),
within the Kafka nonnegative 32-bit ID range. Explicit values, including zero,
remain authoritative. IDs without a usable suffix remain unset; no ordinal
allocation or renumbering occurs. This default belongs to the shared resolved
configuration consumed by preview and planning, rather than a React-only value.

BIND uses a default zone TTL of 300 when the deployment does not override
`defaultTtl`. A DNS-client deployment without `dnsServerRef` resolves to the
first BIND deployment in alphabetical ID order. An explicit reference remains
authoritative, including invalid references that still require correction.
The same reference helper feeds validation, configuration preview and the
native DNS-client runtime projection. No BIND deployment means the existing
missing-server finding; malformed zones/placements remain validation errors.
These are derived defaults; Verify never writes them back to desired state.

The initial portable project is a normal Ansible project:

```text
project/
  project.yml                  # optional machine metadata/compatibility
  inventory/
    hosts.yml                  # desired hosts and normal Ansible groups
    group_vars/all/platform.yml # service topology, endpoints and policies
    group_vars/<group>.yml       # ordinary service/group overrides
    host_vars/<host>.yml         # host/member desired overrides
  ansible.cfg
```

This multi-file layout is one versioned project contract. It avoids a proprietary launcher and does not make the role contract depend on a monolithic Installer DTO.

The Ansible-only user configures inventory and ordinary variables only.
`platform_desired_state` in `group_vars` owns logical deployments and policy;
host `platform_deployments` owns logical members and physical placement.
Generated identities, fingerprints and locks are machine-owned under
`platform_generated_state`, conventionally in
`inventory/group_vars/all/platform-state.yml`. They are not desired
configuration and are never merged back into `platform_desired_state`.

The repository `ansible.cfg` is part of the standalone execution contract.
It requires `hash_behaviour = merge` so inventory policy maps can recursively
overlay role defaults; execution environments must use this configuration.

Core playbooks validate the project and produce an ephemeral resolved workspace:

```text
.runtime/<run-id>/
  inventory/
    hosts.yml
    group_vars/
    host_vars/
  resolved/plan.json
  private/                 # runtime-only, restrictive, cleaned
  events/
  result.json
```

The resolver must:

- validate every reference before generation;
- resolve service modes, member roles and dependencies;
- preserve explicit placements;
- derive named inventory groups deterministically;
- deduplicate endpoints, SANs, ports and dependencies;
- report conflicts instead of silently correcting intent;
- emit stable ordering and canonical fingerprints;
- never write plaintext secrets into ordinary variables.

Generated workspaces are disposable evidence, not editable project state.

## Standard playbook interface

CORE-01 publishes one filesystem playbook entry point. From the installed or
checked-out Ansible Core root, validation uses:

```text
ansible-playbook -i <project>/inventory/hosts.yml playbooks/validate.yml
```

The collection does not currently publish `platform.core.validate`,
`platform.core.plan`, `platform.core.apply` or `platform.core.verify` collection
playbooks. Plan, apply and verify entry points will be named only when their
playbooks exist and their contracts are tested. The contract requires standard
Ansible inventory and automatic inventory-relative loading of normal
`group_vars` and `host_vars`. Playbooks write versioned machine-readable
artifacts separately from human diagnostics and return documented exit
behavior.

A later convenience CLI may wrap these commands, but it remains optional and Ansible Core, projects and roles must work identically without it.

## Plan

The immutable plan contains at least:

- contract, Core and planning-protocol versions;
- stable project identity, project revision and fingerprint;
- relevant catalog/service-definition and artifact-requirement fingerprints;
- phases, actions, dependencies and targets;
- required runtime credential references and purposes;
- reboot requirements;
- warnings and acknowledgements;
- deterministic plan fingerprint.

Planning is target-contact-free and contains no observed facts, repository
probe results or selected package source. `REPOSITORY` versus `OFFLINE_BUNDLE`
is resolved only during execution through the established target-scoped source
resolver.

No executor may introduce an undeclared mutating action.

## Events and results

Ansible callback plugins emit normalized events. Consumers never need to parse decorated stdout.

EXEC-OBS-01 implements the managed `platform.core.execution_events_json`
aggregate callback. The trusted controller enables it and supplies only
semantic identities. The shared `execution_lifecycle` writer resolves paths,
owns cross-process sequence/append/flush and protects critical capacity.
Task-detail failure is best effort and emits one normalized degradation
diagnostic per affected action; critical lifecycle integrity remains
fail-closed. `no_log` task names and all raw module results are excluded.

For task events, the existing `serviceDeployment` display field keeps the
controller-supplied infrastructure deployment when present. Within application
operations, the callback otherwise resolves only the scoped public identity:
`application_runtime_job.instanceId`, then `application_instance_id`, then
`application_library_id`. Post-install scripts bind these existing scoped
selectors from their selected target, falling back to the script's application
and library. General preparation has no deployment value. This
also applies to `no_log` task metadata; arguments, environment and raw results
remain excluded. Go and UI transport and display the field without inferring
application identities. Plan action deployment references are unchanged.

The Execution Node journal is authoritative. GetEvents returns bounded pages
to Go RunObserver, which maintains the operator's local Installer mirror and
typed subscribers. Local mirror errors cannot change the remote run result.
The existing runtime terminal artifact is `ExecutionResult` with state
`SUCCEEDED`, `FAILED`, `CANCELLED`, `INTERRUPTED` or `CORRUPT_ORPHANED`; richer published result
projections below remain distinct from this private lifecycle artifact.
See [EXEC-OBS-01](work/execution/exec-obs-01.md) for exact bounds, evidence and operator usage.

Event identity includes:

- schema version;
- run, phase, action, host and service deployment identifiers when applicable;
- task state and elapsed time;
- safe message and structured error code;
- redaction metadata.

Final result includes:

- `SUCCESS`, `PARTIAL`, `FAILED`, `CANCELLED` or `INTERRUPTED`;
- outcomes by phase, host and action;
- changed/reboot-required summaries;
- verification findings;
- references to sanitized full diagnostics;
- exact Core, collection, role, payload and artifact versions.

### Optional Ansible gap profiling

The diagnostic callback observes only `applications:apply` on the Execution Node.
The controller checks for an empty, owner-only, mode-0600 regular file named
`profile-ansible.enabled` in its execution state root at playbook startup.
The marker must belong to the controller user and be less than six hours old.
It enables every new Apply on that node until removed or expired. Removing it
does not stop an active trace. For the standard root-owned runtime, enable it
before starting the installation, then remove it after the run.

```sh
sudo install -m 600 /dev/null /var/lib/platform-installer/execution/profile-ansible.enabled
# Start the installation through the normal Installer flow.
sudo rm -f /var/lib/platform-installer/execution/profile-ansible.enabled
sudo sh ./scripts/profile_execution_run.sh --ansible-gaps --library szi --top 15
```

The last command prompts for a run if several are available. Alternatively pass
the run ID as a positional argument or use `--events /path/to/events.jsonl`
with the matching `ansible-gaps.jsonl` beside it. Add `--application grant-access`
to select transitions adjacent to tasks carrying that exact deployment ID.
The library-wide view also covers unattributed work. Existing runs without a
trace cannot be reconstructed.

The private run-local file contains monotonic times, process CPU, task UUIDs and
fixed timing categories. It is created exclusively with mode 0600, bounded at
approximately 32 MiB and independent of the authoritative journal. Task labels
come from existing events. The collector instruments the installed Ansible
methods for the playbook lifetime and ignores unavailable method hooks. Collector
failure must leave task results unchanged. The timings include measurement cost.

For the linear strategy the report measures from the last result callback to
the next start with a result, including intermediate includes without results.
It separates controller work during tasks from those gaps. Each elapsed interval
is charged to the innermost observed method. Other time includes uninstrumented
work and scheduler delays. Worker measurements span TaskExecutor.run and can
overlap with each other and the controller. Never add worker CPU or elapsed
time to a gap.

The variable collection breakdown distinguishes direct VariableManager calls
from calls through HostVars.raw_get. It times inventory and playbook plugins,
group and host variables, facts, play and role defaults, role and include
parameters, task variables, dictionary merges, reserved-name checks and Python
garbage collection. The breakdown partitions the variable collection total.
Nested Jinja and YAML time stay in their own categories. The profiler does not
read method arguments or save variable names. Old traces retain the original
undivided total. Use matching versions of the profiler and report script.

The report cannot by itself distinguish remote I/O from all other
waiting. A missing end marker indicates a partial profile.

## Runtime role-variable transfer

Core-derived per-host role variables use `platform.core.runtime_role_variables`
and its narrow action-only `platform.core.apply_runtime_role_variables` adapter.
The adapter copies the current host's validated `platform_*` mapping into facts
without templating individual scalars: integers and boolean-shaped strings retain
their original types independently of Jinja native mode. It has no service rules,
Go dependency, target transport or file writes; it rejects task arguments/invalid
names, reports `changed=false`, and preserves `no_log`. Built-in `set_fact` was
insufficient because non-native mode coerced numbers and strings such as `false`.

Settings declared `x-memberInputOnly` remain keyed by member identity in the
private `<variablesPrefix>member_inputs` mapping. Core transfers resolved values,
including computed member defaults, through the existing role-variable map;
the role consumes them while constructing individual instances. They never
become one host-wide scalar or edits to portable inventory. Kafka `nodeId` uses
this mapping when no explicit member value is present in ordinary inventory.

## Registered loop-result convention

For ordinary per-member render/copy operations with downstream changed-member
tracking, use the standard Ansible loop variable `item`. Registered results then
retain member identity in `result.item.id`; a tracking loop reads `item.item.id`.
Templates may use a descriptive task-local alias (for example,
`vault_member: "{{ item }}"`) without changing the registered result contract.
Product loops retain their declared tuple shape (for example `item.item[0].id`).
Do not introduce service-specific result extraction into the generic lifecycle.
Explicit custom loop variables remain appropriate where nesting requires them,
but their result consumers must match that explicitly declared contract.

## Secrets

The standalone Core accepts secrets through a replaceable runtime provider, initially protected files, environment-owned descriptors or Ansible Vault where explicitly configured. The portable project contains only references and required-secret metadata.

Secret values must not appear in:

- project YAML;
- generated normal inventory variables;
- plan or result;
- events;
- command-line arguments;
- audit or diagnostics.

## Offline trust

SHA256 provides integrity but not authenticity. Artifact and Core manifests therefore use a signature-neutral envelope with:

- manifest format version;
- payload identifiers and hashes;
- signer/key identifiers;
- signature records as extensible data;
- verification policy and evidence output.

The concrete signature technology can be selected later without changing artifact lookup or project semantics.

### Direct library resource keys

Standard Ansible tasks merge library package resource_defaults, instance
resource_defaults and explicit selected resource.parameters, in that order.
Kafka uses resource_defaults.kafka.topics; PostgreSQL uses
resource_defaults.postgresql.databases. Defaults alone select/create nothing.
Before parameters and ENV expand, each placement receives
application_topics.<connection>.<resourceId>.name and
application_databases.<connection>.<resourceId>.name (plus resourceId).
Only selected resources of the matching kind on that connection's provider are
exposed; contexts reset per placement. Missing keys fail instead of falling back.
The same merged resources feed provider jobs and plan identities. PostgreSQL
account databaseAccess.databaseRef remains the resource ID, sharing the JDBC
name without an additional binding map. PostgreSQL database names allow hyphens;
existing identifier, ownership and SQL quoting checks remain.

SDKU uses direct keys without topicBindings. Legacy topicBindings lists/maps
remain supported; explicit legacy maps overwrite colliding direct keys. Removing
those maps restores direct access. Migration must remove old authored SDKU maps.
Resource IDs are unique across kinds: SDKU Kafka alarms and PostgreSQL alarms_db
are distinct. PostgreSQL ef-store retains its own database. No UI/Go resolver or
second desired-state store is introduced.

### Library-owned connection declarations and ClickHouse history

Applications may select a unique list of library connection keys, e.g.
connections: [clickhouse, kafka, redis, vault]. Library connections remains a map
of full library_binding/protocol/purpose declarations. Old application declaration
maps remain supported. Core validates keys and normalizes declarations once per
library and application package pair. Ansible resolves connection values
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


Redis name references use resource_defaults.redis.keys and redis.key selections;
shared ENV and app grants read the normalized library_resources map. Redis data
lifecycle is excluded; existing account ACL jobs are unchanged. See
[Redis key bindings](work/application-libraries/configuration.md#redis-key-name-bindings)
for precedence, isolated evaluation order and template variables.

### Runtime bundle catalog

Execution runtime bundles generate their derived `catalog/service-catalog.yml`
from the copied `services/*/service.yml` packages. The shared catalog generator
relocates schema/compatibility references and calculates definition/catalog
digests. The development fixture catalog under `examples/catalog/` remains
separate and is not a runtime-bundle input. A new bundle catalog digest belongs
to that bundle; this does not rewrite existing project locks or active bundles.

Authored `service-manifest/v1alpha2` uses `artifacts[].artifactRef`, a local ID
in the fixed sibling `artifacts.yml`. Only policy (`requiredOffline`, activation
extensions) belongs in the service manifest. Artifact names/versions/platforms,
filenames and SHA-256 belong in the metadata file. The shared catalog generator
validates both documents and expands them into the existing runtime v1 catalog
definition; authored v1 input is rejected. Missing/duplicate refs
never turn into empty requirements.

The bundle builder projects supplied `runtime-input/artifacts/<service>/` files
into staged metadata and native role defaults before generating the catalog.
RPM NAME/VERSION/RELEASE come from `rpm -qp`; artifact OS/architecture come from
one explicit `--platform` OS/architecture pair. Extra dependency RPMs stay bundle
components. Kafka archive roots, launcher and JAR markers identify Apache or
Confluent distributions without extraction or program execution. One combined
Confluent archive supplies both logical refs and enables the existing shared
distribution mode in staged defaults. Apache plus separate Confluent remains
supported on RED OS. Repository source files and runtime-input are never rewritten.

On ALT x86_64 select `--target-os altlinux` or `altlinux-c10f2` for SP,
or `altlinux-p11` for p11. Supply only
`runtime-input/artifacts/kafka/confluent-community-8.3.2.tar.gz`.
Both logical IDs use the digest of the Confluent entry in
`services/kafka/artifacts.yml`. Disabling Registry still requires that archive
for Kafka. An empty bundle can serve other services. Planning Kafka without
the archive fails the required-offline check. Java 21 headless and OpenSSL
use the configured APT-RPM repository and branch-specific builds in the
role's `vars/alt.yml`. The Registry-only phase requires the installed builds
and an existing marked distribution.

For standalone Ansible outside a staged bundle set the following variables
alongside the normal Kafka inventory and TLS inputs. Supply the approved
controller archive path in `platform_kafka_artifact_path` and its SHA-256
with the `sha256:` prefix in `platform_kafka_artifact_checksum`.

```yaml
platform_kafka_schema_registry_use_kafka_distribution: true
platform_kafka_version: "8.3.2"
platform_kafka_archive_directory: confluent-8.3.2
platform_kafka_install_directory: /opt/confluent-8.3.2
platform_kafka_script_extension: ""
```

ClickHouse staged defaults include per-package
`platform_clickhouse_package_releases` and
`platform_clickhouse_package_architecture`; existing ownership and install
checks consume these instead of a hard-coded `-1.x86_64`. Manual inventories
on RED OS without these variables retain the previous `1`/`x86_64` defaults.

For ClickHouse on ALT x86_64, select `--target-os altlinux` or
`--target-os altlinux-c10f2` for SP and `--target-os altlinux-p11` for p11.
Supply the three upstream 26.8.14.3-1 RPMs
under `runtime-input/artifacts/clickhouse/`. The builder checks their exact
names and SHA-256 against the service metadata before staging ALT artifact
identities. The Execution Node still uses its own `--platform`. A bundle
without ClickHouse files remains usable for other services.

APT version matching cannot establish compatibility with those pinned bytes.
Under REPOSITORY_THEN_OFFLINE only the verified bundle qualifies here.
Apply checks the current deployment, branch, architecture and manifest digest,
then verifies each delivered RPM. The role tests all missing packages in one
local RPM transaction before installing. An absent branch defaults to c10f2.
Direct paths and a repository fallback are excluded. Existing TLS and Keeper checks apply.

### Automatic application image metadata

Application `defaults.image` remains the packaged image selection. An installation
may override `platform_desired_state.applicationLibraryDeployments.<id>.applications.<slot>.overrides.image`.
No parallel image_artifact/reference or operator-authored SHA/size is required.
Application image settings use a named image reference. Image IDs and
`@sha256:` references are rejected in those settings. The installer checks
local availability by the planned Docker Image ID and uses the named reference
in Compose. Registry manifest digests still pin internal downloads.
`build_execution_runtime_bundle.py --application-images-file images.txt`
reads one `IMAGE artifacts/app.tar` pair per UTF-8 line. Archive paths are relative
to `--runtime-input`. Blank lines and full-line `#` comments are ignored.
Repeatable `--application-image IMAGE artifacts/app.tar` entries can also be supplied.
The builder indexes each Docker-save archive without loading it. Its image ID is the config
digest; its archive digest and size belong to `components`, not the image entry.
Docker-save archives do not prove a registry manifest digest for an @digest alias.

Installer startup reads the bundle manifest without scanning component files.
During preparation the Execution Node checks non-image components once before
use. Docker TARs indexed by `containerImages[].archiveRef` are checked by path,
file type and size only, including during delivery to Docker hosts. A file also
declared as a service artifact retains the service checksum requirement.
Same-size corruption may escape detection. Docker load and image identity
checks still apply. Explicit full bundle validation and publication retain
component checksums.

The offline builder writes a distribution directory with one optional
`imageArchive` record (path `offline-images.tar.gz`, compressed size and SHA256).
`components` and `containerImages[].archiveRef` describe the unpacked runtime.
The Installer sends the compressed file unchanged by SCP, outside `bundle.tar`.
The Execution Node extracts only the indexed regular files into the candidate,
checks sizes and gzip integrity, and discards the staging area after preparation.
Allow space on the node for both compressed and expanded images during preparation.

For bundles without `imageArchive`, the Installer sends indexed Docker TARs
directly via SCP, once per archive. Other components travel in `bundle.tar`.
To include the images in that archive too, set
`platform_application_archive_images: true` in the `application_runtime` role's
`defaults/main.yml` before building the bundle. The default is `false`, including
for older bundles without this key. This bootstrap option is read from the
packaged defaults before Ansible runs, so inventory overrides do not apply.
The existing recursive transfer fallback still applies when tar is unavailable.

The `platform.core.application_runtime` role creates one private directory per
library under `platform_application_image_tmp_dir` on each Docker host (default
`/tmp`). Override it in inventory, for example with
`platform_application_image_tmp_dir: /data/docker-tmp` in group variables.
Use an existing absolute path writable by the SSH user and traversable by the
Docker account. Reserve room for the two largest missing TARs on each node,
in addition to Docker storage. The library play dispatches one delivery
task across hosts up to Ansible's fork limit. Each host processes the missing
archives independently, grouped by Docker account. When the SSH and Docker
accounts differ, the host needs `setfacl` and ACL support for the staging
directory. Docker receives read access to its TAR only. Each host loads one image at
a time. While Docker loads the current TAR, Ansible transfers the next one.
The next load waits for the previous command to succeed. The last or only
load runs synchronously. The role removes the private directories after use,
including on task failure. The default background load timeout is 7200 seconds
(`platform_application_image_load_timeout`). No registry credentials are needed
for this offline flow.

The native `applications/images/inputs.yml` and `applications/images/prepare.yml`
playbooks resolve inputs locally, then use built-in setup/uri tasks on selected
targets. They require no Docker daemon for metadata inspection. Config/manifest
parsing and hashing use small filters; networking, node credentials and delivery
remain ordinary Ansible tasks. `applications/images/plan.yml` composes these steps
with the existing target-free machine planner. Supply the normal project/catalog,
bundle, runtime-release and deployment-order variables. For a manual invocation,
pass session-only registry values by runtime reference through a private extra-vars
file (`platform_application_image_secret_values`), never tracked inventory.

Installer negotiation uses PrepareApplicationImages in execution-runtime v1alpha6,
capabilities v1alpha10, plan v1alpha7 and execution-manifest v1alpha5. Preparation
binds to the saved revision/runtime; the fixed protocol then feeds frozen metadata
to BuildDeploymentPlan and the existing execution path. No Go/UI registry resolver,
new planning worker or persistent secret store is introduced. An older runtime
retains its explicit legacy-lock path. Source/identity policy and verification
remain in Core. See [the plan](work/application-libraries/application-image-metadata-plan.md).

### Application task transports

Application stages may run on `localhost` with `connection: local`. Tasks
delegated to provider/image target hosts explicitly select `connection: ssh`,
including inherited `include_role`/`include_tasks` apply blocks. `delegate_to`
alone does not guarantee a remote transport. Controller operations remain
local; package scripts select `local` for `runOn: execution_node` and `ssh` for
the default/explicit target mode. Explicit inventory connection variables
retain ordinary Ansible precedence.

### Terminal package scripts

Application/LibraryPackage v1alpha3 adds `phase: post_install`. The resolved
plan appends `APPLICATION_LIBRARIES_POST_INSTALL` only when selected packages
declare active terminal scripts. It runs after successful library Apply with
per-library health checks, never inside Verify, never after failure/cancel and never for skipped
libraries. The standalone entrypoint is
`ansible-core/playbooks/applications/post-install.yml`. It resolves
script contexts without image/container/provider preflight, reads only required
existing Vault fields and calls the existing `package_script` role sequentially.
Order: libraryOrder index, order, id, scope (library first), instanceId, hostId.
`execution: once` is once per scope in this invocation. Every new Apply calls
the script again; the script reports `status: ok` and actual `changed: false/true`.
`argv`, `secretInputs`, `target` and `run_on` keep their existing meanings.

New plans use plan/v1alpha9 and execution-manifest/v1alpha7; existing plans
without terminal scripts retain their previous versions. Execution capabilities
v1alpha12 advertise `applicationPostInstall: ApplicationPostInstall/v1alpha1`.
No new script editor or product-specific runner environment is introduced.

Apply derives the ordered placement script keys once in the existing startup
schedule, grouped by library, instance, phase and scope. The index contains
only identifiers. Each host binds its own arguments and current credential
paths at dispatch. Standalone role calls can derive the same order from the
controller jobs when the schedule is absent.

Provider hooks may opt into package-v1alpha4 batching. Core preserves ordered
provider boundaries and exact secret-reference isolation; the product script
receives original argv arrays through PLATFORM_SCRIPT_BATCH_FILE and owns its
single-session authentication. package_script remains context-free. Every invocation uses ordinary idempotent source copy. Only exact provider/
route/host/bridge network discovery is reused within the Ansible process.
Vault instance Apply performs one full fresh preflight before document writes;
deferred delivery does not call that same preflight twice. Existing generated
password runtime files retain the identity already provisioned before delivery.

Generated credential sources support `profile: password` (the existing
15-character mixed-class password) and `profile: client_secret` (32 random ASCII
letters/digits). An omitted profile means `password`; unknown profiles are
rejected. Library `shared_secrets` can use these same generated sources. Core
prepares one private value per logical shared field, gives that same reference to
provider callbacks, and publishes it through the existing owned Vault document
after provider success. Resolve/Verify/Plan do not generate or expose values.
Repeated Apply reuses an existing published value; before first publication the
existing retry/reconciliation limitation in ADR-047 still applies.
