# UI-DESIGN-01 — Installer V2 interaction architecture

Status: DONE (design only). This document defines the future desktop
interaction model; it does not introduce Wails, React, SQLite desired state,
or a second project model.

Owner refinement (2026-10-27): Plan infrastructure rows have one installation
checkbox per service deployment beside its Apply action. It controls Apply and
Verify together; all checkboxes start enabled. The infrastructure checkbox
selects/clears all and shows an indeterminate state for a partial selection.
Skipped deployments remain selectable after Core removes their operations, with
an explicit skipped label and no progress contribution. Clearing all uses the
existing infrastructure-Verify skip path. Changing selection requires a new plan
and approval; selection is locked during a run. Existing provider integrations
remain active. The current running UI must not be reloaded for this change.

Static reference views are in [ui-design-01-mockups.html](ui-design-01-mockups.html).

Owner refinement (2026-11-02): library Resources immediately lists database
declarations from the imported library defaults, without a manual Add action or
a successful Core snapshot prerequisite. Editing creates only an explicit
override; resetting it restores inheritance. Core computes expressions and
effective database selections. The existing Project diagnostic area also shows
safe failure reasons from application resolution before snapshot construction;
no second error panel or new verification action is introduced.
Incomplete application settings return ordinary project findings and the existing
project-error status. They do not select "Проверка недоступна" or mark the
Execution Node as failed; available Core infrastructure values remain visible.

The 2026-09-05 [project creation design](ui-project-creation-design.md) extends
the reference with a metadata-only new-project entry and empty states. UI-01A
accepted its exact lifecycle and ownership boundaries in the
[contract freeze](../work/ui-01/ui-01a-contract-freeze.md); no production implementation was
added by that decision.

Owner-approved mockup refinement (2026-09-05) supersedes the older navigation
below: Topology precedes global Certificates and Services pages; Services
shares its editor with the Topology entry;
the project header carries name/path/edit state. One session credential applies
to all target servers. Execution details are collapsed by default. The HTML
includes an explicitly simulated create/edit/review/save flow, never disk writes.

For the current Services page, the owner selected the master-detail layout:
the deployment list and search stay visible on the left while the selected
deployment editor remains on the right. Topology links select the exact
deployment/member in that editor. Long parameter lists scroll inside the
right-hand parameter column rather than moving the service list.

Owner refinement (2026-11-02): local application/library package import reads
the version from its manifest. Do not request a version or expected SHA in the
import form or compare an operator-supplied SHA. Keep manifest/file validation
and the existing review/save transaction.

The page-level import choice for applications selects the full
`application-packages` directory and reviews every nested package together.
Single-application import belongs in the application instance screen and uses
its declared application ref. Library import still selects one library package.

Adding a library selects all its slots with locally available exact package
refs, including optional slots. Importing applications includes the matching
missing slots in all existing libraries in the same review/save operation.
The review lists those additions. Preserve existing instance overrides and do
not select unrelated versions. Save/Verify alone never changes selection.

Owner refinement (2026-11-02): connection dropdowns use UI-only presentation
filtering for standard declared roles: postgres/postgresql, redis/sentinel,
vault, kafka/schema-registry, clickhouse and sso. Filter deployments by their
service type, using connection roles rather than arbitrary binding names.
Unknown roles retain unfiltered choices. Keep saved incompatible values visible;
do not rewrite them. Core remains authoritative for compatibility/admission.

Owner refinement (2026-12-15): in Applications, stage each unambiguous
library connection in the creation command, including provided connections,
TLS profiles and the library endpoint group. Leave empty and ambiguous lists
unselected. Opening Connections for an existing library fills missing unique
choices in one draft edit. Selecting or clearing a connection updates the
draft immediately. Preserve explicit resets in the draft and keep project
Save separate.

Owner refinement (2026-10-31): omit service/member settings without a supported
editor instead of rendering read-only placeholders. Ordinary computed settings
remain visible. Project verification is invoked from the shared header and its
findings are shown on Project; Topology and Certificates do not duplicate those
actions/errors. Certificates retain current verified identity/SAN rows.

Owner refinement (2026-10-27): Services, Applications and Installation remain
unavailable until Core has returned the service configuration projection for the
current saved revision and selected runtime. Fetch it automatically after
Execution Node readiness and after a saved revision changes. Show waiting/errors
within the existing Execution Node status; retry through its existing check
action, without a separate projection panel or button. Preserve one successful
revision/runtime observation across page navigation. This supersedes the static
mockups' ungated links, adds no desired-state store, and does not replace a fresh
authoritative deployment plan or execution approval.

Owner refinement (2026-10-09): runtime-secret reference fields are omitted
from the service and member parameter lists; they are configured through
the existing Secrets dialog. Show its action card only when the service
catalog declares runtime-secret settings or secret inputs.
The card reports presence for that deployment only: green «Установлены»
when all declared inputs exist in the current session, amber «Не установлены»
otherwise. Project references alone do not establish presence; this status
does not authorize execution or replace Core checks.

Owner refinement (2026-11-02): registry login/password fields open immediately
from saved library credential sources. Opening and saving the session inputs
does not stage the project or query Core. Values use the existing bounded
project session; Core maps their sources to current requirements before use.
Source identifiers are internal and are not shown in the form.

Owner refinement (2026-11-03): application and provided-library-connection
session secret inputs follow service input's local pending lifecycle. Saving
the project is sufficient; Project Verify and READY Execution Node are not
input prerequisites. Core still authorizes resolved requirements before use.
Show «Секрет задан» / «Секрет не задан» beside the credential account or provided
connection heading, based on read-only session presence, and refresh it after
submission and tab reentry. Unsaved source changes must be saved first.

Owner refinement (2026-11-16): the Services and Applications pickers show a
green check when all session inputs for the row are present, or an amber
exclamation mark when at least one is missing. Each icon has a tooltip and an
accessible status label. On the Applications screen, the library row represents
its provided connection credentials, and each application row represents its
own credential inputs. Rows without session inputs have no icon.

Owner refinement (2026-11-03): manual Project Verify and automatic Verify after
Execution Node preparation update «Проверено» and the corresponding Core
snapshot together. Applications' provided-connection addresses must refresh from
that same snapshot without requiring another click on Verify. An absent or
mismatched verified projection cannot be shown as a new successful verification;
late replies for a replaced project/revision/node/runtime are ignored.

Owner refinement (2026-11-02): library registry entries authorize their scoped
image sources without a separate node-list edit. Endpoint selection is stored
in `bindings.endpoint.endpointGroupRef`. `bindings.secrets` automatically selects
the library Vault provider; remove the separate "Для секретов" action and do not
write duplicate `vault_ref`/`vaultRef` metadata. Library Save moves legacy endpoint
and Vault pointers into the canonical bindings while retaining their selections.

Data directory overrides for Kafka, Redis, ClickHouse, PostgreSQL and Docker use the
same catalog-driven parameter editor. The service package provides the field
label and help text. Redis and ClickHouse configure a root with member
subdirectories; Kafka and PostgreSQL configure the member directory. Docker's
deployment-scoped `dataRoot` configures the rootless daemon directory. The UI
shows that changing a path does not migrate existing data. Target path safety
is checked by the service role before mutation.

Execution Node preparation refinement (2026-10-09): after successful
preparation, invoke the normal node check automatically and publish the new
runtime context together with its readiness evidence. Runtime replacement
must not leave the screen at «Не проверено» awaiting another manual click.

After cancellation, discard the current plan projection and refresh the
authoritative installation state. Consumed plans are stale, never approved
or runnable; preserve the cancelled run as history. A new execution requires
a fresh plan and approval, including current secret checks. When state has no
current plan ID, clear the old plan card rather than retaining its approval.
While execution is STARTING/RUNNING/CANCELLING, the Plan tab retains the
immutable run-plan snapshot for viewing. Creating, approving or starting
another plan is disabled; cancellation remains available. A consumed plan
is unavailable for reuse, but that must not erase the active run's snapshot.

Owner-approved refinement (2026-10-06) for Topology → **By servers** selects a
compact three-panel layout: a server picker, a scrollable placement list and a
concise selected-server summary. Placement and service/member configuration
remain separate actions; member settings are labelled as participant settings,
not node settings. Long server and placement lists scroll within their panels.
This refinement supersedes the older static By servers example below, while
preserving the existing service-settings and member-settings navigation.

Owner-selected visual refinement (2026-10-07) for Topology → **By services**
uses design option 1: a dense divided service-instance list without separate
cards, a visually dominant selected-instance and placement panel, and a concise
topology summary. Reuse
the shared Servers icon and soft status-chip language where it helps scanning.
This is presentation-only: do not add inferred service health/readiness,
change topology actions, or alter the existing placement and settings routes.
The current static Topology HTML remains an older interaction illustration;
the production React screen and the UI-01F contract are authoritative for
available data and actions.

Owner-selected visual refinement (2026-10-07) for Topology → **By servers**
uses the same compact picker language: render servers as a divided list with a
soft blue selected row rather than separate cards. In the placement rows, keep
the placement-edit action primary and service/member configuration outlined,
matching the By services action hierarchy. This changes presentation only and
preserves the existing server selection, placement, and configuration flows.

ADR-027 (2026-09-15) further separates local **Save**, optional **Project
Verify**, and mandatory fresh **BuildDeploymentPlan**. The current binding
semantics are in [the owner-change architecture](../work/ui-lifecycle/ui-save-verify-architecture.md).

Owner decisions `OWNER-APP-CONFIG-01/02` add one required server type to new
Installer-created servers. The UI receives stable IDs and display labels from
the Go-loaded versioned application config; React does not own the list. Type
is descriptive metadata and future template-slot input only. It remains
separate from server identity and cannot select services, placement,
Execution Node or source policy. Legacy missing and locally unknown valid types
remain readable without automatic defaults or rewrites.

## Application libraries editor — C design proposal (2026-10-15)

### ClickHouse table schemas (owner-authorized 2026-10-17)

The existing Resources flow selects ClickHouse databases. Base table definitions
in library resource_defaults and their group_vars overrides are file-only: do not
display DDL/schema controls or include them in common application parameters.
Unrelated UI Save must preserve those authored fields. Core resolves table sets,
engines and fingerprints. Verification/plan diagnostics use the existing flow.

### Redis key references (owner-authorized 2026-10-19)

Resources adds Redis key names from resource_defaults.redis.keys. Reuse existing
provider selection, explicit name/clear reset and fresh Core preview. Hide SQL,
Kafka and management-mode fields; omit mode on Save. The selection describes a
name used by shared ENV/application ACL, not key data creation or ownership.
Existing draft/Review/Save/reopen and secret sessions remain unchanged.

### Kafka topic resources (owner-authorized 2026-10-17)

The library Resources tab adds Kafka topic creation/editing beside databases:
name, Kafka binding, managed/existing, optional partitions (default 1), automatic
RF/minISR and arbitrary key=value topic properties. Effective RF/minISR are shown
only from the fresh Core projection. Startup lists resources compatible with each
declared Kafka connection. Selection uses ordinary draft/Review/Save; an explicit
empty selection and Reset to application defaults are distinct. No UI calculation,
ACL grant or implicit authored ENV edit is introduced. Named role maps use a
resource select per declared role; ENV templates consume those roles in Core.
Reset removes only that role override; explicit clear remains incomplete.
Legacy lists retain checkboxes. Resources may select a declared resource_defaults
ID and provider without copying inherited parameters. Empty override fields
restore defaults; names/settings are shown from Core, unresolved without a fresh
projection. Default table schemas remain hidden. Existing resource pages and
lifecycle are reused; no additional navigation is required.

### Library common defaults (owner-authorized 2026-10-17)

The library editor adds a Common parameters tab with ENV and configuration
parameters, reusing ApplicationValueFields and the existing draft/Review/Save.
Package values come from library defaults; authored changes belong to the library
deployment's overrides in group_vars. Slot definitions describe membership and
inherit_defaults; SDKU contains no slot overrides. Applications retain their own
package defaults and individual group_vars overrides. Frontend slots opt out.

Only Core composes these layers. Instance Startup uses a fresh saved-revision
Core inherited baseline, with a host selector where placements differ. After
edits or Reset the old baseline is not presented as current: show that saved
project verification is required. Removing an override is a node-free Save;
it does not trigger Verify or installation. Existing projects without common
defaults retain their controls. This is part of the
[common defaults plan](../work/application-libraries/library-common-defaults-plan.md).

The [C technical plan](../work/application-libraries/milestones/c/c-technical-plan.md)
adds Applications between Services and Installation. The HTML now includes a
synthetic master-detail prototype: library deployments and recipe slots on the
left, scoped settings on the right. It demonstrates navigation, tabs, filtering,
explicit overrides and separate resolved/observed information. Creation/import
and Review/Save buttons describe their intended flow; they do not implement disk
writes or production bindings. No real installation status is simulated as proof.

Reuse the existing project edit/review/save lifecycle and runtime secret dialog.
Core owns identities, precedence, providers and execution. Origin is currently
RESOLUTION_SCOPE, not per-field provenance. Placement remains library membership.
Installation retains B4 services checkbox, saved infra evidence or fixed Verify
prefix, and library Apply/Verify. Approval of this proposed design is required
before production C implementation.

### Production layout (approved 2026-10-16; UI-only implementation)

The separate [interactive application editor mockup](application-editor-production-mockup.html)
proposes a Portainer-inspired settings layout within the existing project shell:
library/instance navigation, image and independent Host/Container overrides,
and focused tabs for connections, credentials, files, startup and observed state.
Package defaults and explicit resets remain visible. Library membership stays
at library scope; editing uses the existing draft/Review/Save lifecycle and
installation remains on Installation. Owner revision adds a library instance ID
defaulting to the library name, with override/reset. The latest owner-approved
secret layout groups application connection fields by bound deployment, with
Vault binding, KV mount and an overridable application base path (`app_gateway`).
Each deployment has its own KV document, for example
`secret/app_gateway/qa-postgresql` and `secret/app_gateway/qa-clickhouse`.
Field names are independent between documents; repeated names do not imply
shared credentials. Redis and Sentinel share a document when bound to the same
deployment. The synthetic Agent preview lists each document separately.
Each row uses the same name for its Vault key and manifest variable, followed by
value source and inline value. Example fields are PG_USER and PG_PASSWORD,
plus declared Redis/Sentinel/ClickHouse fields. Renaming updates the synthetic
materialization preview; actual manifest/template compatibility is Core-owned.
Runtime values stay outside Review/Save. Existing Vault and generated sources
do not accept inline replacement values. Agent renders a package-defined file;
the mockup does not imply automatic process environment injection.
The password-free connections block and runtime-secret modal are removed.
Production integration reuses the existing runtime-secret lease. Owner limited
implementation to UI on the existing contract: existing library IDs stay read-only
(new IDs default from the package name), and writable KV document/key mapping
remains unchanged. The grouped editable KV mapping is design-only until a separately
authorized Core extension.
This is a synthetic, memory-only design artifact, not production UI or Core
acceptance. Production contracts are unchanged; no direct container controls are added.

### Existing-contract secret binding editor (2026-10-16)

Owner extension 2026-10-21: generated application passwords use the existing
source selector and draft/Review/Save. Generation happens in Execution Node Core
during Apply; the editor accepts no generated plaintext value and explains saved
value reuse. It is offered for password fields, not usernames. Managed KV paths
and materialized Agent secret references omit project ID (for example
`secret/data/sdku-dm/shared`); explicit external Vault references remain authored
sources. No UI generator, Generate button or new Wails method is added.

The production HTML mockup now includes the subsequent UX audit refinement:
compact deployment cards with inline credential variable aliases/reset, session
password entry next to its source, and database access tables (five PostgreSQL
and two ClickHouse example databases), plus Redis ACL. It removes instance Vault
binding/path editing, administrative service credentials and generic Agent
settings. Account mode is separate from a confirmed whole-account reset.
General shows readiness instead of application parameters; endpoint and Core
diagnostics are secondary disclosures. The footer distinguishes form input,
draft, review and save. All values/results remain synthetic and memory-only;
this design is not evidence of production implementation or target acceptance.
Browser checks passed at 1440/1024 widths, including exclusion of runtime values
from Review; rendered screenshots were inspected.
Owner follow-up removes the instance Connections tab from this mockup. General
contains a service/deployment summary linking to library connection settings;
Secrets retains deployment headings. Library connection ownership is unchanged.
The following owner refinement also removes the instance Ports tab from the
mockup: General now contains image, compact library/service summary, readiness,
Host/Container ports and endpoint hostname/port/protocol. The redundant image
scope hint is removed. General fits without vertical scrolling at 1024x900 in
the browser check; 1440x900 was rendered and visually inspected as well.
Owner baseline: 1440 and 1024 CSS pixels are the primary desktop widths. Below
1024 keep a minimum 1024-pixel layout with horizontal scrolling; do not add a
smaller/mobile composition. This is the acceptance rule for subsequent UI work.
Owner refinement (2026-10-21): each application secret username/password row
stays on one line, including variable names, source controls and actions.
Long variable names use ellipsis with full names on hover; multi-parameter
sources use horizontal scrolling when needed. Inline secret status/shared-use
messages use an accessible information indicator with the full tooltip.
For a literal username, show the value projected by the current Core snapshot
when the field is unfocused and unchanged. Focus opens the authored/package
source for editing; leaving an unchanged field restores the Core value.
Only the authored input enters draft/Review. Without current Core evidence,
show the original source; React never evaluates Ansible/Jinja expressions.
Production follow-up integrates the compact General layout and removes instance
Ports/Connections tabs while retaining Parameters. Source provenance stays
expandable and separate, with the existing per-side port writer/reset. Library
connection editing remains library-owned. Mockup-only HTTP readiness path and
free public endpoint hostname/port do not match the existing contract: production
retains typed container/healthcheck readiness and the established endpoint editor,
with Core owning resolved public addresses. No new Core fields are implied.
Owner follow-up merges instance Parameters into Startup: ENV and Configuration
settings are distinct blocks using their existing environment/parameters writer
settings. Configuration settings are hidden when both package and authored
parameters are empty. The instance now has five tabs; library tabs are unchanged.

Owner refinement (2026-10-21): Startup ENV uses one row per scalar:
key | value | stage to draft | reset to default. Long keys use ellipsis with
the complete key on hover. Type and inheritance information is available on
hover over the value; there is no Advanced/manual-type/structure chooser for
ENV. Existing input inference converts canonical finite safe numbers and
true/false automatically; leading-zero identifiers, oversized numbers, IPs,
versions and Ansible expressions stay strings. This is UI input conversion,
not Ansible evaluation. The Add parameter button sits in the instance header
beside Reset settings and is shown on Startup. It adds an ENV key through the
existing environment override writer; draft/Review/Save/reset are unchanged.

Owner follow-ups (2026-10-21): application Startup ENV retains package-declared
defaults even when shared inheritance awaits Verify. Label these as source
declarations; do not merge library precedence in React. With a fresh saved
revision and selected placement, show Core placement.environment as the current
value, including inherited keys. An unchanged, unfocused field shows Core;
focus edits the existing source, and blur restores Core. Dirty/stale/draft
contexts stop showing the projection as current. Only authored text enters
Review/Save; preserved templates in Core remain preserved in the UI.
Default values are available in key/value tooltips. Per-key library/application
origin labels and a Core provenance extension were explicitly declined.

The command/user/restart block uses three columns at both1440 and1024 widths.
Library Common parameters ENV and application General Endpoint use the same
compact key/value/draft/reset rows; nested Endpoint fields keep their hierarchy
and also use compact rows. The library ENV Add parameter button is in its header.
These are refinements of the existing editors and writers, not new contracts.

Owner temporarily hides database/topic/Redis/from-default resource add actions
in the library Resources and secrets screen. Existing configured resources and
their edit/remove actions remain. The full selected list is grouped by deployment
inside a vertically scrollable420px table with sticky headings; no pagination.
The table includes database, Kafka topic and Redis key defaults alongside explicit
resources. Editing or resetting an inherited row uses the existing override flow.
The older HTML prototype does not show these refinements;
the owner requests resolve that layout discrepancy.

The production Secrets tab edits `overrides.provisioner.secret_bindings` through
the existing writer. A row binds a process variable to an account's `username`
or `password`; credential values, KV document paths and Vault fields are unchanged.
Package rows can override their source and reset to package defaults. A custom
variable adds an alias and can be reset/removed. Core's recursive combine preserves
package variables: another name does not rename or delete the original package
variable. The UI states this explicitly. Other bindings (including shared secrets)
and Agent settings remain untouched. Core generates the existing process-supervisor
env_template; no new resolver, credential persistence, Go DTO or Core semantics.

### Secrets account/access refinement (2026-10-16)

The approved follow-up extends Core access semantics while retaining the preceding
credential binding contract. The instance Secrets tab groups by provider deployment
and connection alias, with username/password source rows and application-variable
names, then a flat database/rights/actions table. No schema/object columns or
account per database. Add/Edit/Delete stages ordinary account settings; PG offers
SELECT/INSERT/UPDATE/DELETE/CREATE, CH SELECT/INSERT. CREATE creates objects inside user schemas of the selected library-managed database; it does not grant database CREATE, ownership or membership. PG rights apply to all user schemas
and existing/future objects for the owner and explicit creator roles. An explicit
legacy-policy switch requires confirmation and Review; opening never broadens
grants. Ownership is permitted; removing DML does not remove owner authority.
Owner refinement (2026-10-21) removes the verbose schema/CREATE/ownership help
from the access block without changing these semantics.
The database column and access selector display the current Core resource's
database name (`parameters.name`), with authored name/reference as fallback
when no current projection is available. Option values and saved databaseRef
remain resource keys; displaying a name never rewrites the binding.
Redis/Sentinel use the existing structured commands/keys/channels
editor, preserving provider restrictions. Runtime input remains inline through
the existing lease; no KV rename/new secret store is implied. Current evidence
and outstanding gates are in the Secrets access journal, not this design section.

Owner refinement (2026-10-21): Kafka accounts show an ACL table directly in
Secrets, including topic references/names, consumer groups, matching pattern and
operations. Other declared ACL resource types remain visible and are preserved.
Use the current saved-revision Core credentialRequirements projection; without
fresh evidence label the authored/package declarations as unresolved. Explicit
override edits the existing account grants list through draft/Review/Save; reset
removes only grants. Existing authored expressions remain editable as source.
Starting an override from Core explicitly copies its effective list; projected
values then become authored values. Core retains validation/provider authority.
The table describes desired grants, not observed broker permissions. Removing a
declaration does not revoke an already issued ACL. The HTML prototype has no
Kafka ACL table; this owner-authorized production refinement extends its existing
Redis/access layout without introducing new contract fields or execution flows.

### Inline resource secret entry (2026-10-21)

On the application instance Secrets tab, runtime credential rows accept the
secret value directly. Existing references stay authored as before; selecting
a new runtime source stages an automatic opaque reference through the existing
writer. Values go only to the session Broker after Save and a fresh Core snapshot.
Core snapshot credentialRequirements and descriptors provide the exact mapping;
React never resolves templates. The lower instance-wide secret form is removed.
The resource header displays deployment, service type and one aggregate presence
chip: all required runtime values present / at least one missing / unavailable.
The Save/Core prerequisite hint also appears in this header, not per field.
Presence is read from Broker without exposing values or renewing TTL. Shared
references warn that replacement affects all consumers. Registry retains its existing flow. Library provider credentials and shared secrets accept values inline in their settings. The Installation Plan has no secret-entry form (owner decision 2026-10-22).

## 1. Product principle

Platform Installer is a visual editor and orchestrator for the same standard
Ansible project used by an Ansible-only operator:

```text
inventory + group_vars + host_vars + ansible-playbook
                    ^
                    | reads and edits approved, user-owned documents
             Platform Installer
```

The portable project directory is the only desired-state authority. Backend
indexes, drafts, plans, observations, run history and UI preferences are
operational state only. `platform_generated_state` remains machine-owned and
read-only in normal UI flows.

## 2. Navigation and application shell

After a project is opened, **Installation** is the default operational page.
Global navigation is a persistent vertical sidebar. Every project page also
shows the current Execution Node application context in the shell; it is not
portable project desired state. Clicking its status opens Servers and the
Execution Node panel. Its primary items are:

| Page | Responsibility |
| --- | --- |
| Projects | project selection, path, compatible Core/catalog/payload and project health |
| Servers | physical server inventory, transport and readiness |
| Topology | service instances, placement, roles and entry-point configuration |
| Certificates | PKI profile intent, Core-derived consumers/SAN preview; no runtime issuance |
| Services | settings of the same topology deployments, including PKI profile references |
| Applications (C proposal) | library deployments, recipe slots, bindings, placement and authored overrides; execution remains on Installation |
| Installation | current-revision readiness summary, plan and deployment lifecycle; it does not prepare the Execution Node |
| Logs | historical runs, audit and sanitized diagnostics |
| Diagnostics (Диагностика) | always available, including before opening a project. The Demo view displays sample metrics. Its separate monitoring server dialog keeps entries in the current window and makes no network requests. |
| Help | offline help and troubleshooting entry point |
| About | UI build version and date, version and build date of the currently selected Runtime Bundle, application configuration schema and server types. Dates use UTC. A missing bundle date stays unknown. |
| Settings | portable project data-root and resource-name prefix through Review/Save, plus separate application-local information; staged project values are highlighted and say that project Save is still required |

Installation has local navigation: **Summary**, **Plan**, **Execution**,
**Result**. Execution Node selection and preparation belong to Servers, not an
Installation Preparation page. Topology, Certificates and Services are global pages, in that
order; topology creates instances and placement before profile/settings editing.
Findings and service rows link contextually to **Topology** or **Servers**,
depending on whether the action changes placement or physical-host readiness.

The practical desktop minimum is **1024 × 720 px**. At roughly 1250 px and
below, three-pane views collapse into a vertical sequence; at narrower widths
the sidebar collapses to icons with accessible labels, local tabs scroll
horizontally, and tables retain horizontal scrolling rather than hiding data.

The production target is a fixed-height application shell, not a vertically
scrolling browser page. The project, saved/draft state, Execution Node and
installation status remain visible in the compact header on every page. Long
lists, tables, forms and task events scroll inside their own bounded regions;
primary page actions and dialog actions remain reachable at 1024 × 720. A
dialog is centred within the viewport, has a bounded scrolling form and a
visible action footer, and retains keyboard focus until closed. Its opening
control receives focus again on close. The HTML mockup demonstrates these
layout and interaction goals; it is not proof that the production Wails UI
already meets them.

### Shared typography and dialog rhythm

Use the current Certificates screen as the production typography reference:
page title 22 px, section heading 14 px, subsection heading 13 px, primary
text and form controls 12 px, secondary text 11 px, and helper/caption text
10 px. Dense event/data tables may use 10 px to preserve information density;
branding may remain larger. Apply the same hierarchy on every application
screen and modal instead of page-specific heading scales. Modal forms use a
compact 10 px vertical gap, 16 px inner padding, and approximately 1.3 line
height; labels and their controls are separated by 4 px. Long forms keep
bounded internal scrolling and visible action footers.

The global installation label has distinct **plan not ready**, **not started**,
**running**, **failed** and **completed** states. It reflects the authoritative
run/plan lifecycle, not the currently selected tab or the number of callback
events. During execution, progress is confirmed plan actions divided by total
planned actions; the current action, deployment and target host remain visible.
On failure, the last confirmed percentage remains visible. Only a terminal
successful run reaches 100%. An observer disconnect is shown separately from
execution failure. If the backend cannot provide a trustworthy action count,
show the stage and current task without inventing a percentage. The mockup's
state selector changes demonstration data only and never starts execution.
Owner amendment 2026-10-25: Core may provide display-only `progressSteps` inside
the application Apply action. Show shared preparation and each installed library
as child rows. Count these leaves instead of the parent; ordinary infrastructure
and post_install actions retain one unit each. Owner amendment 2026-10-27 removes
global application Verify from new Core plans; legacy Verify rows remain supported
when present in a saved plan. Skipped library installations
have no work unit. The percentage measures confirmed work units, not duration.
Only explicit Core ACTION events confirm child completion. Terminal failure or
cancel leaves an active child unfinished, without adding progress. The parent
action and its failure remain visible. Original plan snapshots retain the child
descriptions for reconnect; older plans remain supported without children.
Protected service outputs have a separate delivery status. After a service
successfully applies and Core publishes its output, Installer attempts delivery
for that deployment and run. Terminal observation retries pending outputs of
that run. A delivery failure leaves the run result and the next Start independent.
Pending packages
from older runs remain available for explicit retrieval. Show source run ID and
generation for each package; local delivery does not delete the remote copy.
Owner refinement (2026-10-09): Result uses one action to check the Execution
Node and save undelivered packages encrypted locally. Verified local files
are labelled «Сохранён на инсталлере» and have no receive action. Hide the
combined action when the complete listed set is already delivered; local
receipts and file validation remain authoritative after reopening a project.
If controller preparation reports `OUTPUT_BUSY`, show a plain-language alert
on the Execution screen: a protected service-output package from an earlier
run remains on the Execution Node and was preserved to prevent overwrite. Give
the operator a direct action to inspect and retrieve pending protected outputs;
never recommend deleting the remote package or expose its contents.

### Shared visual language

The Servers screen is the primary reference for restrained monoline icons and
semantic status chips. Reuse that visual language without changing each
screen's approved layout: consistent outline icons for page and section
identity, the shared Certificates-derived typography scale, and compact status
chips with a soft fill. A status chip always includes a text label and a
mnemonic symbol; color alone never carries meaning. Use green for ready or
confirmed, amber for pending or attention-required, red for errors and
destructive actions, blue for selected or informational state, and gray for
unknown or neutral state. Do not tint whole table rows to indicate status.
These rules are presentation only; backend/Core status remains authoritative.

For the Execution tab, the owner refined the layout on 2026-10-09: the existing
full-width status/progress summary remains above two panels in a 1.9:1 width
ratio, with more space for the event table. Fixed table columns keep all five
event fields visible, allowing long task/deployment text to wrap.
The left panel shows events, and the right panel shows ordered plan actions,
their target hosts/deployment and observed status. Each panel scrolls independently.
No separate event-details block is shown.
The execution panels have a 4 px vertical gap and no additional card margins,
so the lower panels fill the remaining height. The global explanatory banner
about local Save is removed from all screens; workspace content uses its space.
Action outcomes come from existing run progress; unavailable evidence is not
presented as success. Narrow windows stack the two panels.
The live table keeps the latest 512 events only
and auto-scrolls to the newest event on updates; it has no pagination. This is
presentation-only and does not change run lifecycle, progress calculation or
the separate «Журналы» page.

Owner refinement (2026-11-03): add a separate «Вывод Ansible» column only to
the selectable columns on «Журналы». Show Core's bounded `ansibleOutput` as
plain text. Effective `no_log` results have no output. The execution screen
keeps its five existing columns and does not render the raw output.

## 3. Installation as the project home

The page has six compact regions in this order:

1. Project breadcrumb, page title and aggregate state.
2. Execution Node readiness prerequisite summary: selected node, current
   capability/revision state and a link to Servers. There is no setup or
   preparation card on Installation.
3. Saved-project state with a separate optional **Verify project** action and
   `UNVERIFIED/VERIFIED/INVALID/STALE/UNAVAILABLE` indication.
4. Compact current-stage status beside the Installation title, such as
   “Текущий этап: План · ожидает одобрения”. It remains visible on every
   Installation local page and reflects the authoritative plan/run lifecycle.
   The Summary/Plan/Execution/Result tabs are navigation only; there is no
   second stage strip. Project Verify is not an execution authorization stage.
5. Readiness and actionable findings. Each finding contains plain-language
   impact, technical code in Advanced view, and an explicit destination.
6. A plan preview grouped by Servers, Services and Certificates, with one
   page-level **Generate plan** action on Summary.

The Plan tab shows the reviewed plan and its ordered actions. After the exact
acknowledgements, **Одобрить и начать установку** invokes one Go composition of
approval and Start. Approval failure never enters Start. A previously approved
plan retains **Start execution** for retry; it remains disabled while
the run is active or any existing plan/runtime prerequisite is unmet. When
blocked, the action area lists every known plan finding and unmet prerequisite,
including any missing session-only credential, with a safe explanation and
code. It does not add a Certificate-page link; certificate secrets remain
configured on Certificates.
Approval checks that every password required by the fresh Core plan is present
in the current session. Missing entries are listed by service deployment and
field; the plan remains available for retry after entering them on Services.
Approval and Start errors appear in a dedicated card directly below the plan
summary, before protected output settings, with the safe machine code followed
by its Russian explanation.
After an approval attempt fails, keyboard focus moves to that error card,
including when a repeated attempt returns the same error.
Immediately before Start, Go checks the same requirements again because a
session secret may have expired or been cleared after approval. Conditional
service inputs follow their existing operation-specific runtime rules.
The phase list uses collapsible summaries with action counts and target nodes;
long phases initially show a few actions with an explicit control to reveal the
rest. The protected-output password form is collapsed after the password is
set and open only while it still needs to be provided.

The Summary action requires READY Execution Node, a saved canonical project and
no unsaved edit-session changes. It always invokes fresh
`BuildDeploymentPlan`; prior optional Project Verify is neither required nor an
authorization shortcut. Plan findings decide whether approval and
`StartExecution` can follow. Its disabled explanation links to the Servers
Execution Node panel or Save state. Installation never selects, prepares,
bootstraps, activates or updates the Execution Node.

The UI distinguishes desired state, observed state, finding, proposed action
and execution result. A green TCP check is not presented as Kafka health;
Kafka status remains a result of the corresponding verification entrypoint.

For a full installation with application libraries, Installation exposes the
existing `applicationVaultSources` choice per Vault deployment: session inputs
from infrastructure Secrets (`RUNTIME_INPUT`, default), or the protected output
of Vault bootstrap in this run (`CURRENT_RUN_BOOTSTRAP`). This is an execution
option, not portable desired state or a secret value. Changing it discards the
displayed plan and requires a fresh plan and approval. Library-only execution
always uses infrastructure session inputs. Core validates provider eligibility
and owns delivery; the UI never obtains the plaintext bootstrap token.

## 4. Global pages

### Projects

Project shows display name, optional technical ID, opened path, inventory
source, `ansible.cfg`, Core/catalog/payload compatibility, execution-node
binding and health. Advanced mode shows document origins and compatibility
details. It does not contain service settings or placement editing.

It also owns the portable-project transfer workflow: **Import project** and
**Export project**. These actions are project lifecycle operations, not a
replacement for normal Git/Ansible workflows.

#### Export modes

The export dialog has two explicit modes:

| Mode | Carries | Removes or replaces |
| --- | --- | --- |
| **Full configuration** | canonical desired project documents: server inventory and transport metadata, service deployments and settings, explicit member placement/topology, endpoint/PKI intent, compatible catalog lock and artifact lock | facts, reachability/elevation results, generated state, plans, run history/logs, runtime workspaces and secret values |
| **Template** | the same service, configuration, topology and intent shape | concrete servers and execution-node selection are replaced with deterministic, first-class slots `SERVER-1`, `SERVER-2`, …; every placement formerly using one server refers to its one corresponding slot |

Secret references may be represented as opaque metadata only when the portable
project contract supports them; password values, private-key material, token
values and PKI private keys are never exported. The exported form is a
versioned portable project bundle; its exact container representation and
template-slot schema are an Ansible Core contract, not a UI-defined DTO.

#### Import flow

Import is preview-first and creates a new project directory. It never merges
or overwrites an already opened project. The preview shows the format/schema
and Core/catalog compatibility, export mode, counts of service deployments and
role placements, and any safe findings. For a template it presents every slot
with three choices: bind it to an existing server, add a desired server through
the standard Servers form, or leave it unresolved. One binding rewrites every
placement referencing that slot. Unresolved slots are allowed to preserve a
reviewable topology, but become `ACTION_REQUIRED` and block plan/apply until
they are resolved.

After a full import, servers may retain safe desired transport metadata and
opaque credential references. The UI requires the operator to bind an
unavailable runtime credential through the current-session secret broker; it
does not prompt to copy a credential into the imported project. The backend
validates the imported bundle and target document revisions before creating the
new directory, preserves supported unknown extension fields, and surfaces an
explicit incompatibility rather than silently migrating semantics.

### Servers

Servers is the physical-host page: inventory, transport metadata, readiness and
host-local preparation. It provides **Add server**, per-host editing, **Check
all servers** and **Check configuration** actions. The inventory row shows the
desired host/transport declaration, while its expanded read-only detail shows
the last discovered hostname, OS, architecture, capacity, relevant runtime
capabilities and connection observation. It does not own deployment placement
editing.

Execution Node uses one **Статус** indicator for its latest check and
preparation: **Не проверен**, **Проверен: Требуется подготовка**,
**Проверен: Подготовлен**, and explicit unavailable, incompatible, blocked or
error states. An existing but older active runtime is **Проверен: Требуется
обновление**, not **Подготовлен**. The check compares the observed active
bundle digest with the verified project bundle and explains a mismatch before
plan creation or execution. A newer preparation result replaces the older
check state; a later check supersedes the prior preparation display. After the
operator confirms preparation, the status reads **Выполняется подготовка**
until the operation returns its final result. The inline panel shows packing,
transfer, staging, verification and activation for the confirmed plan. The
percentage describes processing on the Execution Node only.

The current Servers screen uses an inline Execution Node panel where the static
mockup shows an older dialog. A soft green outline marks the next available
action inside that panel: check the selected server or node, plan and explicitly
confirm preparation when the check requires it. Once the node is READY, the
existing Project Verify button in the header receives the same outline for an
unverified saved project. The hint stops during an operation and never changes
action availability or interprets infrastructure status beyond the existing
backend results. Reduced motion keeps a static outline.

The page may accept a password or private-key path only as a current-session
runtime credential input. A server record stores transport metadata and, at
most, a `SecretRef`; it never stores the password or private-key material in
the project, inventory, logs, diagnostics or application preferences.

The owner-approved Servers layout keeps the vertical order (session credentials,
server list, Execution Node) while compressing session credentials into a
single horizontal desktop row. Its status is shown inline with the explanation;
at narrow widths the fields wrap into a responsive grid. Only long server lists
scroll independently, while the page header and Execution Node remain visible.

Previous-run inspection belongs to an outline button inside the Execution
Node panel on Servers. After inspection, show one previous run ID, its original
revision and authoritative state, with **Подключиться** for an active run.
Attach restores Installation / Execution through the existing reconnect,
subscription and Cancel methods; it never repeats Start. No history/status list
or separate recovery page is added. New starts retain the safe display projection
of the original plan in the existing local run record. Attach restores that
projection and initializes action progress before replaying events. Legacy
records without it keep the explicit unavailable-plan/percentage state; the
display snapshot never authorizes Start or approval.
When bundle detection on Project is blocked by an
unconfirmed run, show a Russian explanation and a link to Servers: restore SSH
credentials and host-key trust there, then choose **Проверить прежний запуск**.
Do not show `INSTALLATION_RUN_ACTIVE` as the operator-facing explanation.

### Topology

Topology owns a header-level **Add service instance**
action and **Save topology** action. It has three local tabs:

- **By services:** three panes — deployment list; logical members, roles and
  host placement for the selected deployment; topology validation and concise
  deployment summary. The selected deployment pane shows concise identity,
  service, mode, placement and state facts, followed by role-first host cards.
  Member cards open the matching member section of Service settings; the
  aligned deployment action opens settings for the selected service instance.
  Placement editing is the single route for adding, moving or clearing
  assignments (removing every row and applying an empty placement clears it).
  Keep one action row for placement, instance settings and deletion; do not
  repeat settings buttons inside each host card.
- **By servers:** three panes — server picker; roles and services on the
  selected server; server summary/readiness.
- **Entry points:** derives one row per endpoint-capable deployment with an
  `endpointGroup`: service, group, resolved FQDN and VIP. Editing assignment
  writes `serviceDeployment.endpointGroup`; editing a group writes only its
  domain and wildcard. Provider-side `endpointGroupRef`, `virtualRouterId` and
  `virtualAddresses` remain read-only from fresh Core evidence in UI-01F;
  their editing and related provider/consumer integration semantics belong to
  UI-NET-01, which precedes UI-01G because provider VIPs may affect certificate
  SAN. UI-01G remains the Certificates editor. This page does not edit endpoint bindings, aliases, listener names,
  ports or Kafka endpoints. Transport/routing UI is deferred with NET-03.
  The screen uses three side-by-side panels for endpoint groups, consumer
  assignments, and Provider/VIP. Invalid Core findings and unverified provider
  draft changes remain visible as compact notices; the UI does not calculate
  endpoint addresses or PKI/SAN effects.

It supports zero to many deployments of every manifest service. A host can own
multiple members, including several members of one Kafka deployment or members
from different deployments. Generic topology speaks only in deployment,
member, role and host; `controller`, `broker` and listener terminology stays
inside the Kafka editor.

Creating or moving a member edits inventory placement. Editing service mode or
deployment-scoped configuration edits its bound `group_vars` document. The
technical deployment ID is stable; rename is unavailable until an explicit
cross-file transition is designed.

**Configure service** in the By services view is a second navigation entry to
the same schema-driven **Service settings** detail screen opened from
the global Services page. It does not create a topology-specific configuration
editor or a parallel save path.
The selected deployment also lists its current member-to-host placements and
offers **Configure member** for each `(deploymentId, memberId)`. The By servers
view offers the same navigation from each member assignment. Both routes open
the existing member section of Service settings; host-scoped deployments,
which have no member identity, open deployment settings instead.

Containers remain a future application-runtime capability, not a global
navigation item in the current desktop shell. When introduced, they must stay
separate from infrastructure services.

### Logs

Logs is historical and immutable. It filters run ID, time, status, service and
host, and renders sanitized operation, playbook, duration, findings, task
events, recap and output references. Installation → Execution is only the
current selected run. Neither page displays runtime secret values.

### Help

Help is an offline knowledge entry point with categories for Project and bundle,
Servers, Services and topology, Certificates, Verify and install, Logs, and
Errors. The landing view contains search and category cards. Selecting a
category opens an article list beside the selected article; search results use
the same reading layout. Articles explain the current UI contract with concise
steps, cautions where needed, and a link to the related application page.
Troubleshooting articles belong to Errors. Help content does not run Core or
change a project.

## 5. Installation local pages

For plans declaring protected service outputs, Installation → Plan collects
and confirms the shared session-only encryption password. The password stays
on the workstation. Output files are saved automatically under the current
project's `secrets/<deploymentId>/<packageId>/`; there is no output-folder selector.
Installation → Result shows safe delivery status and the completed location.
Service credential inputs remain in the selected service's Secrets dialog.

| Local page | Primary content and boundary |
| --- | --- |
| Summary | Execution Node strip, readiness, findings, plan preview and the only **Generate plan** action |
| Plan | Core-owned action order, dependencies, deployments and exact target hosts, with Execution Node shown separately. Empty, stale and blocked plans are explicit; editing configuration invalidates approval. Generate remains on Summary; approval/start belongs to UI-02, not editor save. No per-task dry-run changes are invented before execution. |
| Execution | active run progress, explicit confirmation state, safe task events and final PLAY RECAP; it is read-only for the active execution and does not parse/redact callback text in the frontend. The plan-actions card shows the confirmed RUN_STARTED time above the list in Moscow time, and the matching terminal lifecycle event time below only after the authoritative run state is terminal. Missing or delayed evidence never becomes a workstation-generated timestamp. |
| Result | Observed outcome for a specific runId/planId: successful, failed, skipped and unfinished actions, host-level results where reported, timings and verify outcome. Viewing does not rerun verify. Active runs have no final result; observer disconnect is not execution failure. |

On Servers, Execution Node preparation may reveal advanced SSH/elevation,
package-source and payload checks, but never passwords or raw private-key data.
Installation Result groups plan actions by deployment and target, retaining
success, failure, skipped and unfinished outcomes as reported by the backend;
the detailed task stream belongs in a bounded region, not the main progress
counter. The page must distinguish an active run from a completed Result and
must not imply that opening Result performs another verification.

All user-facing navigation, actions, empty states and safe diagnostics use
Russian. Product and protocol names, IDs and standard technical abbreviations
may remain in their original spelling. Unavailable future pages must not look
like available actions. Keyboard focus, visible focus indication and modal
focus return are part of acceptance, not optional polish. Saved project counts
must come from the local managed projection; absence of a current Core snapshot
is displayed as unknown/not checked, never as a misleading zero.

## 6. Service editor architecture

The editor is driven by the service manifest and generated configuration
schema, never by a React service catalog. It has a service/deployment tree on
the left and a schema-driven deployment editor on the right:

The global **Services** page opens this editor through **Open service
settings** and provides a visible return to Services. The editor is a distinct
detail screen, not an expanded middle pane of the generic overview. Its
sections, fields, validation and help are declared by the selected service
package; consequently service-specific terms belong here only.

- managed settings use manifest type, validation, scopes and `ui.label/order`;
- settings follow the package's numeric `ui.order` across sections, so data
  directory settings can remain first without service-specific React rules;
- advanced settings use a separate native-property editor;
- manifest `x-reservedAdvancedProperties` is displayed as protected and is
  validated before save/apply;
- optional service-specific panels may improve a complex object editor, but
  receive the manifest model and cannot create parallel rules.

For Kafka, a listener panel presents named listener identity, purpose,
protocol, port and bind/advertised address. Kafka resolves one effective
`tlsProfile` at deployment/member scope; every SSL listener in that effective
member configuration consumes that same profile as read-only derived data.
The UI never assigns a certificate profile or independent `tlsProfile` to one
listener. A permitted member override changes the effective profile for all of
that member's SSL listeners. Listener names are data, not UI constants.

### Metadata sufficient now and gaps

`service.yml` already supplies service ID, modes, roles, placement constraints,
setting kind/type/scopes/validation, labels/order, advanced boundary and
reserved properties. `configuration.schema.json` supplies structural schema.
No new Core topology model is required for a read-only UI design.

Before UI-01, add only versioned presentation metadata to service packages:

- field description/help and group/section;
- renderer hint for complex objects (`keyed-object`, `listener-map`, raw JSON),
  not a frontend business rule;
- display/enable conditions expressed as declarative metadata where needed;
- explicit user-facing role labels and optional role ordering;
- reserved-property messages suitable for normal UI.

Do not add default values to schemas: role defaults remain the authority.

## 7. PKI editor

Certificates presents Infrastructure TLS with CA, certificate profile, TLS
profile and materialized-state sections. Normal flows expose MANAGED CA,
profile references, calculated SAN preview, Materialize and Verify. Defaults
are shown as inherited role defaults and are not written merely because they
are displayed.

Advanced mode may show issuer, SAN, EKU, validity, fingerprints and store
format. TLS profile settings provide a write-only password input for generated
PKCS#12 Java keystore/truststore files; the value is held in the active
Installer session and never redisplayed or saved in project state. The project
stores only the fixed opaque reference `runtime:pki-store-password`.
It shares the project-secret input lifecycle, independent of SSH credentials:
SSH renewal/recheck retains it, transport renewal does not extend its shared
secret-input TTL, and project/session clearing removes it with other inputs.
Replacing only this password updates the current session directly and does not
create a project draft command. Changing TLS profile settings still creates a
draft command; the password remains session-only in either case.
Private keys, password files, raw OpenSSL/keytool commands and PKI runtime
paths remain hidden. A password change can rebuild derived stores from the
existing validated PEM identity without issuing a new certificate. Imported/
external CA, automatic certificate renewal, JKS and general mTLS editing remain
unavailable until their separate contracts exist. An explicitly changed
managed certificate request may be reissued only as an exact, Core-selected
action in a fresh approved Installation plan. The Certificates page does not
trigger a separate issuance path.

The owner-approved Certificates layout uses a left-side ordered PKI type
navigator and a right-side editor/list for the selected type. The PKCS#12
session password is entered in TLS profile settings; the dependency guide is
a compact strip. Its graph is a CA → certificate profile chain that branches
to independent TLS profile and certificate scope objects. The bottom Core
section remains read-only evidence and verification, not certificate issuance.

## 8. Effective values, origins and opaque data

The UI displays Core's resolved projection; it does not evaluate Ansible.
For a managed setting it shows a value state and source:

| Projection state/source | UI treatment |
| --- | --- |
| `RESOLVED` / role default, deployment or member source | display value and source |
| `STATIC_REFERENCE` | display resolved value and reference |
| `DEFERRED` | expression, read-only effective value |
| `UNRESOLVED` or `CYCLIC` | blocking finding with source location |
| computed/reserved | read-only derived label |

`physicalOrigin` becomes an Advanced “Source” link, not a primary form field.
The backend must expose logical relative path, source kind and writable status;
it must not invent physical placement from variable names.

Unknown variables are preserved. The UI classifies them as:

- **KNOWN:** manifest-mapped and editable through a typed control;
- **OPAQUE:** preserved, optionally visible in an Advanced raw-variable view;
- **OPAQUE_EXPRESSION:** visible but not visually editable;
- **UNKNOWN_MANAGED_PROPERTY:** a blocking validation finding.

The UI never replaces an expression with a resolved value or removes an opaque
value during a save.

## 9. Findings, plans and execution

One presentation vocabulary is used everywhere: `PASS`, `WARNING`, `BLOCKED`,
`UNKNOWN` and `ACTION_REQUIRED`. A finding has a stable code, user summary,
affected object, severity, safe technical detail and a typed navigation target
such as `service/deployment/setting`, `topology/host` or `certificates/profile`.

An edit invalidates validation and plan snapshots. A plan is executable only
when a fresh authoritative Core plan has the exact approved semantic
fingerprint. The execution flow is:

```text
validate → plan → explicit confirmation → execute → result
```

The backend owns active runs and structured event delivery, so navigation does
not lose a run. Frontend shows phase, host/service state, current task, safe
logs, retry/cancel capability and a structured final recap. It does not parse
callback text.

## 10. Ansible ownership and write model

| UI action | Canonical owner | Backend action |
| --- | --- | --- |
| add deployment / change mode | bound `group_vars` desired-state document | typed patch, preview and atomic write |
| change managed deployment setting | bound `group_vars` document | typed patch, preserve unrelated data |
| add/move/remove member or member override | inventory `platform_deployments` | typed inventory patch |
| add host / transport metadata | inventory or `host_vars` | typed host patch |
| configure PKI intent | bound PKI `group_vars` document | typed patch |
| view Kafka IDs / PKI fingerprints | `platform_generated_state` | read-only query |
| submit secret | runtime SecretRef session | in-memory broker only |

Save is optimistic and transactional: load revision → frontend draft → local
structural/safety validation and affected-file preview → user Save → compare
revisions/digests → stage and atomically replace approved documents → local
source-view refresh. Core infrastructure validation is a separate optional
Project Verify; execution still requires fresh `BuildDeploymentPlan`. External
change mismatch opens conflict review; it never overwrites silently.
When structural review returns `NO_CHANGE` with no affected documents, explain
that there is nothing to save and do not offer a redundant retry. Session-only
secrets such as the PKCS#12 password remain available for execution but are not
written to project files.

## 11. YAML and Jinja preservation

ADR-018 accepts semantic, not byte-identical, round trips. That is sufficient
for generated state but insufficiently precise for an arbitrary user-authored
document editor. UI-01 must therefore use these boundaries:

1. Read every project without mutation.
2. Write only a backend-approved, explicitly bound source document and only
   the selected typed subtree.
3. Preserve unrelated YAML nodes semantically; surface that comments, ordering,
   quoting and anchors cannot be guaranteed by the accepted policy.
4. Treat Jinja, lookups, vault values, anchors/aliases and unsupported YAML
   constructs as `RESOLVED_READONLY`, `OPAQUE_EXPRESSION` or
   `UNSUPPORTED_FOR_VISUAL_EDIT`; offer source inspection, not destructive
   visual editing.
5. Reject a save if external file fingerprint differs from the loaded revision.

This does not select a YAML AST framework. It identifies the exact future
writer acceptance criteria: an existing Ansible project with opaque variables
and expressions must remain semantically runnable after a supported edit.

## 12. Backend and frontend responsibilities

The future Go backend opens projects, reads catalog/schema metadata, asks Core
for resolved projections, maps typed edits to approved files, validates,
previews, persists with revision checks, brokers runtime SecretRefs, invokes
standard playbooks, normalizes safe events and owns run history.

Frontend owns drafts, page selection, forms, topology rendering, source/value
presentation and requests for query/save/execute. It must not parse/write YAML,
implement Ansible precedence, calculate Kafka runtime configuration, generate
certificates or mutate generated state.

Proposed versioned backend/UI query and command contracts:

- `ProjectSnapshot { revision, documents, catalogDigest, findings }`
- `ResolvedEditorModel { deployments, members, effectiveValues, origins,
  opaqueVariables, fingerprints }`
- `EditPreview { baseRevision, patches, affectedFiles, findings, consequences }`
- `SaveProject { expectedRevision, approvedPatchIds }`
- `RunSnapshot` and `RunEvent { runId, stage, target, status, safeOutputRef }`
- `SecretAvailability { secretRef, state }` — never a secret value.

## 13. Compatibility and acceptance

The generic UI model is valid for Kafka, PostgreSQL pg_auto_failover, Redis
Sentinel, ClickHouse/Keeper, Vault Raft, HAProxy and multiple Keepalived
clusters: it models service deployment, members, roles and hosts, not Kafka
controllers/brokers. Detailed forms remain package-provided specialization.

Future UI acceptance: open a valid SERVICE-02A Ansible-only project, display
hosts, Kafka deployment/members/listeners/TLS/PKI state without conversion,
close Installer, then run the same project through standalone
`ansible-playbook` successfully.

## 14. Owner decisions before UI-01

1. Open-workspace YAML policy: which unsupported YAML/Jinja constructs make a
   document read-only versus requiring an explicit raw/source workflow.
2. Write-placement policy: preserve each existing bound `group_vars` location
   or migrate supported edits to one canonical service file.
3. File-origin representation and stable backend patch identifiers.
4. Deployment-ID rename: prohibit initially (recommended) or design a
   transactional cross-file migration.
5. Persistent run-history location, retention and export policy.
6. Confirm the 1024 × 720 minimum practical window size.

## 15. Proposed implementation sequence

UI-DESIGN-01 is complete. The next product service should be **POSTGRES-01**:
it validates that service metadata and generic topology are not Kafka-shaped.
Production UI then requires a minimal backend read/write and run adapter before
React/Wails work; UI-01 cannot safely precede that backend boundary.

Recommended UI-01 scope: open an existing project read-only, Projects, Servers
and Topology (including Entry points) views, catalog-driven managed-setting display, effective source and
findings navigation, draft/preview/save for a small supported literal subset,
and optimistic external-change detection. Execution, secret entry and rich PKI
editing follow only with their backend contracts.

### Owner refinement: server information (2026-10-08)

Servers and Execution Node use one «Проверить сервер» action. Its modal obtains the SSH fingerprint and requires explicit confirmation; the same exact key supplies installation trust. Read-only Go observations appear in one compact, non-wrapping line below the server: hostname, OS/version/architecture, CPU/RAM, server time and last successful check in Russian Moscow time. «Проверен» is independent of «Сохранён» and runtime readiness. A failed/stale session cannot publish successful observations. This supersedes separate key/check controls in the earlier mockup; see [plan](../work/server-information/server-information-check-plan.md).


«Проверить все серверы» открывает окно с прогрессом, прокручиваемым списком новых отпечатков и результатами. Новые ключи подтверждают вместе. Изменённый ключ блокирует подключение к этому серверу. Остановка действует между узлами.

В шапке сохранённого проекта «Сохранить секреты» заменяет файл `secrets/runtime-inputs.age` только заполненными паролями приложений, сервисов и PKI. «Загрузить секреты» обновляет только поля из файла после проверки пароля шифрования и совместимости всех полей. Остальные значения сеанса сохраняются. SSH, sudo и файлы Vault не затрагиваются.

### B4 owner-approved Installation scope control (2026-10-14)

After the user builds the initial plan, its services block on the Plan tab has
an Infrastructure checkbox. It is not shown before a plan or above the tabs.
The reviewed plan remains visible when the choice changes; services actions are
muted, with Apply rows omitted locally while the displayed plan belongs to the
previous scope. Checked selects
FULL_PROJECT; unchecked selects APPLICATION_LIBRARIES_ONLY and visually mutes
infrastructure. While the displayed plan belongs to the previous scope, the Plan
tab locally omits SERVICE_APPLY rows from the services block but leaves the
underlying Core plan unchanged; this is only a display projection, not an
execution plan. Once Core returns the selected-scope plan, the UI displays it
without filtering. If fresh Core Build finds compatible saved infrastructure Verify
evidence, the plan contains library Apply and optional post-install actions. If that evidence is missing
or stale, the same plan includes infrastructure Verify before library Apply;
it does not include infrastructure Apply or create another plan/approval. A Core
Verify failure stops the run before libraries. Library Apply includes per-library
container/healthcheck verification; new plans have no separate global library Verify.
The choice is local
presentation state retained across navigation, not portable desired state.
On Approve, Core builds the selected scope; the previous plan cannot be approved
or started for that selection. During an active run the choice is locked. Existing Plan/Approve/Start/
Execution/Result are reused. Core observations display current plan verification,
source run IDs separately in Advanced, and cached observations as UNKNOWN only.
The full application editor and further visual redesign remain C scope.
The static mockup remains a generic full-plan example and does not demonstrate
the checkbox-driven local display projection; it is not an execution-scope
authority.

B4 owner amendment (2026-10-14, final): the services checkbox is local presentation
only and never calls Core. On Approve, a changed scope first builds an authoritative
plan with the existing mode-aware API. Only that returned plan can be approved.
New acknowledgements, changed runtime/revision/node, or re-including infrastructure
require reviewing the returned plan before another confirmation. No separate Build
click is required for the scope change. Libraries use Apply with per-library
health checks, followed by optional post-install actions; Start is
unavailable while the displayed plan differs from the selected scope. This replaces
the earlier B4 instruction requiring an explicit fresh Build after checkbox changes.

Historical B4 credential completion (2026-10-15; superseded by owner on 2026-10-22): Plan added a compact «Секреты библиотек» dialog, using the existing runtime-secret dialog styling and Core-derived applicationInputs. The selected service's Secrets dialog remains unchanged. Password values remain in the existing session Broker/lease, never desired state. This is a minimal integration addition to the Installation mockup, not a library editor.

C owner refinement: the application slot Parameters tab edits image, host
(published) and container ports, inherited from package defaults. Explicit overrides
have independent reset actions; reset removes authored values rather than copying
defaults. Core remains responsible for resolution and port conflicts.

C owner refinement: add application Secrets for credentials of every declared
connection, using typed source settings and the existing runtime input dialog.
Connections without username/password requirements show their actual TLS/PKI/Vault
binding contract. Do not infer a password requirement from a service name.

### Library overview and shared resources (approved 2026-10-16)

Library Overview includes placement and a Docker deployment selector. A unique
Docker choice autofills new-library creation; an existing authored runtime is
preserved. Resources use deployment-grouped rows, explicit Add database,
Configure and Remove actions, and a focused name/binding/mode editor. Two-row pages
keep large lists bounded. Shared secret sources reuse the existing editor behind
named disclosure rows. Changes use the existing project draft/Review/Save flow;
removing a desired resource does not delete an installed database, and changing
its desired name does not promise database migration. Core checks provider and
reference consistency. No public contract or Core change.

Universal parameter addition is name-first: Add parameter asks for the name and
then exposes its value row. Types of existing/package values remain unchanged;
new values infer booleans and safe decimal numbers, keeping ambiguous identifiers
as strings. The detected type is visible; manual scalar type selection and
structured object/list creation are under Advanced. This is input conversion,
not a replacement for Core schema validation or Ansible resolution.
New database resources use the entered database name as their resource key; the
form has no separate ID input. Existing keys stay stable on name changes to
preserve existing references. Provider binding choices are filtered by selected
database type using managed deployment serviceType metadata, with authoritative
provider validation remaining in Core.

Library Connections uses a paged table: named binding, service/TLS reference type,
selected deployment/profile and Stage/Reset actions. Add connection asks for a
name before editing its row. Unstaged row edits prevent paging away; current
reference semantics and project candidates remain unchanged. Vault reference
settings are in a separate disclosure below the table.

Owner revision: Connections now uses a single internally scrolling table rather
than pages. Vault is an ordinary binding row, with the active secret-store alias
marked inline; Select for secrets updates existing vault_ref.binding. The separate
Vault reference form is removed. This supersedes the prior paged-table design.

### Instance General screen (approved 2026-10-16)

General contains image override/reset, a read-only instance identity from the
last Core projection, compact placement/port/connection summary and typed
readiness fields. Parameters live on a dedicated tab. Readiness edits existing
mode, retries and delay only; defaults are displayed from package data, omitted
Core defaults are not guessed, and existing override/reset operations persist
changes. Owner deferred editable instance naming: show Core-projected identity
or Not yet calculated. No Core contract extension or UI-generated instance name.

Ports now displays application-package, library-slot, instance and host settings
as separate labelled sources. Existing Core placement ports are shown separately
with their saved revision. General shows a bounded labelled preview, not a new
UI precedence resolver. Add port accepts name and Host → Container, stages the
complete pair through existing override intents, and preserves per-side resets.
When no sources declare ports, show a clear empty state and Add port action.

### Owner amendment: library files and explicit Verify skip (2026-10-17)

Library General adds the library runtime directory with package default,
group_vars override and Reset; display the Core projection, never resolve HOME
or Ansible expressions in React. Instance forms do not duplicate this field.
Installation Summary and Plan expose one unchecked library-only option:
«Пропустить проверку инфраструктуры — принимаю риски». The existing Approve
confirms the exact flagged plan. Changing the option invalidates the plan;
changing project or execution mode clears the selection. Plan/Result retain the
explicit skip and real verification observation, without a fabricated PASS.
An older runtime rejects the negotiated feature, with no silent fallback.

Stage3 owner-approved extension (2026-10-24): the Plan tab also has a library
table keyed by instance ID, with an «Установить» checkbox per row, checked by
default. Checked means install; unchecked means skip, matching infrastructure
selection. The transport still carries only unchecked IDs as skipApplicationLibraries.
This is local invocation state; it is never saved to defaults/group_vars.
The UI forwards only selected IDs; Core derives provider and consumer scope.
Changing it invalidates the displayed scope and disables approval/Start until
a fresh authoritative plan is built and reviewed. A running execution locks
the table. Project or execution-mode changes clear the selection. Skipped
libraries remain available to selected consumers' integrations; the control
does not disable connections or delete remote objects. The old static mockup
does not show this new table; the approved Stage3 plan defines this extension.

### Direct resource keys (2026-10-19)

Resources selects Kafka topics or PostgreSQL databases from declared default IDs.
Empty name inherits; clearing an override deletes only parameters.name. Show the
Core-resolved name only for a fresh saved revision without drafts. No Ansible
merge or physical-name calculation occurs in React. Schema definitions remain
file-only. Topic binding controls are legacy-only: display them only when the
package or instance declares bindings. SDKU ENV references resource keys directly.

### Library connection keys and ClickHouse history (2026-10-19)

Application connection summary and account/secret controls accept selected library
connection keys and show the existing library declarations by direct reference.
No application binding/protocol/purpose editor is added. Missing keys have no
fallback and are blocked by Core. Legacy declaration maps retain their UI.
Resources also selects ClickHouse DB defaults (history), supports physical-name
override and clear/reset, and displays only fresh Core effective names. Library
identity expressions and table structures remain file-only and are not evaluated
in React. Existing screens/Save/reopen/Verify/plan controls are reused.

### Application images and library registry credentials (approved 2026-10-20)

Instance General retains one image override/reset. Library General adds the
registry host[:port] and a runtime-access assignment. Review/Save persists only
username/password runtime references in registry_credentials; the existing
session-secret form accepts values after Save. Values are never edit-session
project data. Removing an assignment removes its references from desired state.
The list of suggested registries comes from Core; React does not parse images.
Create Plan stays synchronous and uses the shared busy indication «Подготовка
образов и плана…». Registry discovery occurs during that operation, without
network requests on image input or Save. Image digest/size are not form fields.
Real React/Wails/Core acceptance and visual inspection are separate gates.

SZI stage2 owner-approved refinement (2026-10-22): Applications / library Connections edits provided_connections parameters and credential references, and selects Core-derived providedConnectionRef candidates. Instance General edits connections.<alias>.enabled with reset; Secrets reuses existing accounts.<alias>, disabled usage blocks edits without removing data. This extends the deployment-only mockup; it adds no new navigation tab. Effective values and candidates come from current-revision Core only.

Owner refinement (2026-11-02): Applications exposes deletion in the selected
instance header and adding back unselected declared slots on the library General
tab. Delete uses ordinary draft/review/save, preserves imported packages and
installed resources, and removes library placements atomically. The library
Connections tab adds one endpoint group selection inherited through Core/Ansible;
explicit application overrides retain priority. These extend the earlier static
mockup, whose generic application panel does not show these controls. No duplicate
project verification or execution actions are added.

The library placement selector lists only project servers with an authored
placement of that library's selected container runtime. Switching runtime changes
the displayed choices; hidden saved placements are not silently removed. General
no longer exposes the package-reference or advanced placement editors, and the
Resources tab omits shared-secret source editors. Stored package references,
placement overrides and secret sources remain unchanged by hiding these controls.

Owner interaction refinement (2026-11-02): library binding type controls are
fixed/disabled like the endpoint row. Existing role-based presentation filtering
and PKI declarations choose new-row kinds, with SSO shown as an application
connection. Users edit the reference, not its kind. Incompatible saved kinds are
reported locally and remain authored until explicitly replaced; Core still
validates compatibility. This refines the earlier generic connection mockup.
