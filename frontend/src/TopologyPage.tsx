import { useEffect, useMemo, useRef, useState } from "react";
import type { EndpointPreview, OpenResult } from "./backend";
import {
  type EndpointIntent,
  type ProviderIntent,
  EntryPointsView,
} from "./EntryPointsView";
import type { ServerIntent } from "./ServersPage";

export type { EndpointIntent } from "./EntryPointsView";
export type { ProviderIntent } from "./EntryPointsView";

export type DeploymentIntent =
  | {
      operation: "CreateServiceDeployment";
      deploymentId: string;
      serviceType: string;
      mode: string;
    }
  | {
      operation: "DeleteServiceDeployment";
      deploymentId: string;
    };

export type PlacementIntent =
  | {
      operation: "ReconcileDeploymentPlacement";
      deploymentId: string;
      members: Array<{ memberId: string; hostId: string; roles?: string[] }>;
    }
  | {
      operation: "ReconcileHostScopedDeploymentPlacement";
      deploymentId: string;
      hosts: Array<{ hostId: string; roles?: string[]; priority?: number }>;
    };
export type TopologyIntent =
  DeploymentIntent | PlacementIntent | EndpointIntent | ProviderIntent;

type CatalogService = NonNullable<OpenResult["catalog"]>["services"] extends
  Array<infer Service> | undefined
  ? Service
  : never;
type CatalogMode = CatalogService["modes"][number];

type DeploymentRow = {
  deploymentId: string;
  serviceType: string;
  mode: string;
  state?: "new" | "deleting";
};

function deploymentRows(
  managed: OpenResult["managed"],
  intents: TopologyIntent[],
): DeploymentRow[] {
  const result = new Map<string, DeploymentRow>();
  for (const [deploymentId, deployment] of Object.entries(
    managed?.deployments || {},
  )) {
    result.set(deploymentId, {
      deploymentId,
      serviceType: deployment.serviceType,
      mode: deployment.mode,
    });
  }
  for (const intent of intents) {
    if (intent.operation === "CreateServiceDeployment") {
      result.set(intent.deploymentId, {
        deploymentId: intent.deploymentId,
        serviceType: intent.serviceType,
        mode: intent.mode,
        state: "new",
      });
      continue;
    }
    if (intent.operation !== "DeleteServiceDeployment") continue;
    const existing = result.get(intent.deploymentId);
    if (existing)
      result.set(intent.deploymentId, { ...existing, state: "deleting" });
  }
  return [...result.values()].sort((left, right) =>
    left.deploymentId.localeCompare(right.deploymentId),
  );
}

type ServerRow = { hostId: string; label: string; state?: "new" | "deleting" };
type MemberRow = { memberId: string; hostId: string; roles: string[] };
type HostRow = { hostId: string; roles: string[]; priority?: number };
type Placement =
  | { kind: "MEMBER_SCOPED"; members: MemberRow[] }
  | { kind: "HOST_SCOPED"; hosts: HostRow[] };

function finalServers(
  managed: OpenResult["managed"],
  intents: ServerIntent[],
): ServerRow[] {
  const rows = new Map<string, ServerRow>();
  for (const [hostId, host] of Object.entries(managed?.servers || {}))
    rows.set(hostId, {
      hostId,
      label: host.address ? `${hostId} · ${host.address}` : hostId,
    });
  for (const intent of intents) {
    const existing = rows.get(intent.hostId);
    if (intent.operation === "CreateServer")
      rows.set(intent.hostId, {
        hostId: intent.hostId,
        label: intent.address
          ? `${intent.hostId} · ${String(intent.address)}`
          : intent.hostId,
        state: "new",
      });
    else if (intent.operation === "DeleteServer" && existing)
      rows.set(intent.hostId, { ...existing, state: "deleting" });
  }
  return [...rows.values()].sort((a, b) => a.hostId.localeCompare(b.hostId));
}

function finalPlacements(
  managed: OpenResult["managed"],
  intents: TopologyIntent[],
): Map<string, Placement> {
  const result = new Map<string, Placement>();
  for (const item of managed?.memberPlacements || []) {
    const current = result.get(item.deploymentId);
    const members = current?.kind === "MEMBER_SCOPED" ? current.members : [];
    result.set(item.deploymentId, {
      kind: "MEMBER_SCOPED",
      members: [
        ...members,
        {
          memberId: item.memberId,
          hostId: item.hostId,
          roles: item.roles || [],
        },
      ],
    });
  }
  for (const item of managed?.hostPlacements || []) {
    const current = result.get(item.deploymentId);
    const hosts = current?.kind === "HOST_SCOPED" ? current.hosts : [];
    result.set(item.deploymentId, {
      kind: "HOST_SCOPED",
      hosts: [
        ...hosts,
        {
          hostId: item.hostId,
          roles: item.roles || [],
          priority: item.priority,
        },
      ],
    });
  }
  for (const intent of intents) {
    if (intent.operation === "ReconcileDeploymentPlacement")
      result.set(intent.deploymentId, {
        kind: "MEMBER_SCOPED",
        members: intent.members.map((item) => ({
          ...item,
          roles: item.roles || [],
        })),
      });
    if (intent.operation === "ReconcileHostScopedDeploymentPlacement")
      result.set(intent.deploymentId, {
        kind: "HOST_SCOPED",
        hosts: intent.hosts.map((item) => ({
          ...item,
          roles: item.roles || [],
        })),
      });
  }
  return result;
}

function catalogService(
  catalog: OpenResult["catalog"],
  serviceType: string,
): CatalogService | undefined {
  return catalog?.services?.find((service) => service.id === serviceType);
}

function catalogMode(
  service: CatalogService | undefined,
  mode: string,
): CatalogMode | undefined {
  return service?.modes.find((item) => item.id === mode);
}

function serviceLabel(service: CatalogService | undefined, id: string) {
  return service
    ? `${service.displayName} (${id})`
    : `Неизвестный сохранённый тип (${id})`;
}

function modeLabel(mode: CatalogMode | undefined, id: string) {
  return mode
    ? mode.displayName
    : `Неизвестный сохранённый режим (${id})`;
}

function TopologyStateChip({
  state,
  compact = false,
}: {
  state?: "new" | "deleting";
  compact?: boolean;
}) {
  const tone =
    state === "new" ? "info" : state === "deleting" ? "danger" : "success";
  const symbol =
    state === "new" ? "·" : state === "deleting" ? "×" : "✓";
  const label =
    state === "new"
      ? compact
        ? "Новый"
        : "Новый черновик"
      : state === "deleting"
        ? "Будет удалён"
        : "Сохранён";
  return (
    <span className={`status-chip status-chip--${tone}`}>
      <span className="status-chip-symbol" aria-hidden="true">
        {symbol}
      </span>
      {label}
    </span>
  );
}

function TopologyInstanceIcon() {
  return (
    <svg
      className="topology-instance-icon"
      viewBox="0 0 18 18"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="2.5" y="2.5" width="5" height="5" rx="1" />
      <rect x="10.5" y="2.5" width="5" height="5" rx="1" />
      <rect x="2.5" y="10.5" width="5" height="5" rx="1" />
      <rect x="10.5" y="10.5" width="5" height="5" rx="1" />
    </svg>
  );
}

function TopologyServerIcon() {
  return (
    <svg
      className="topology-server-icon"
      viewBox="0 0 18 18"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="2.5" y="2.5" width="13" height="5" rx="1.2" />
      <rect x="2.5" y="10.5" width="13" height="5" rx="1.2" />
      <path d="M5 5h.01M5 13h.01M8 5h5M8 13h5" />
    </svg>
  );
}

export function TopologyPage({
  managed,
  catalog,
  intents,
  serverIntents,
  backendError,
  busy,
  structuralDisabled,
  commandCount,
  onAppend,
  onReview,
  onDiscard,
  activeTab,
  onActiveTabChange,
  selectedDeploymentId,
  onSelectedDeploymentChange,
  selectedHostId,
  onSelectedHostChange,
  onConfigureDeployment,
  onConfigureMember,
  preview,
  verificationStatus,
}: {
  managed: OpenResult["managed"];
  catalog: OpenResult["catalog"];
  intents: TopologyIntent[];
  serverIntents: ServerIntent[];
  backendError?: string;
  busy: boolean;
  structuralDisabled: boolean;
  commandCount: number;
  onAppend: (intent: TopologyIntent) => Promise<boolean>;
  onReview: () => void;
  onDiscard: () => void;
  activeTab: "services" | "servers" | "entryPoints";
  onActiveTabChange: (tab: "services" | "servers" | "entryPoints") => void;
  selectedDeploymentId: string;
  onSelectedDeploymentChange: (id: string) => void;
  selectedHostId: string;
  onSelectedHostChange: (id: string) => void;
  onConfigureDeployment: (deploymentId: string) => void;
  onConfigureMember: (deploymentId: string, memberId: string) => void;
  preview?: EndpointPreview;
  verificationStatus: NonNullable<OpenResult["verification"]>["status"];
}) {
  const [dialog, setDialog] = useState<"add" | "delete" | "placement" | null>(
    null,
  );
  const [placementHostContext, setPlacementHostContext] = useState("");
  const [placementDeploymentId, setPlacementDeploymentId] = useState("");
  const [filter, setFilter] = useState("");
  const rows = useMemo(
    () => deploymentRows(managed, intents),
    [managed, intents],
  );
  const servers = useMemo(
    () => finalServers(managed, serverIntents),
    [managed, serverIntents],
  );
  const placements = useMemo(
    () => finalPlacements(managed, intents),
    [managed, intents],
  );
  const normalizedFilter = filter.trim().toLocaleLowerCase("ru");
  const filteredRows = rows.filter((row) => {
    const service = catalogService(catalog, row.serviceType);
    return `${row.deploymentId} ${row.serviceType} ${service?.displayName || ""}`
      .toLocaleLowerCase("ru")
      .includes(normalizedFilter);
  });
  const selected = rows.find(
    (row) => row.deploymentId === selectedDeploymentId,
  );
  const selectedVisible = filteredRows.some(
    (row) => row.deploymentId === selectedDeploymentId,
  );
  const selectedService = selected
    ? catalogService(catalog, selected.serviceType)
    : undefined;
  const selectedMode = selected
    ? catalogMode(selectedService, selected.mode)
    : undefined;
  const selectedPlacement = selected
    ? placements.get(selected.deploymentId)
    : undefined;
  const catalogReady = catalog?.status === "READY";
  const commandLimitReached = commandCount >= 16;
  const crudDisabled = busy || structuralDisabled;

  useEffect(() => {
    if (
      selectedDeploymentId &&
      rows.some((row) => row.deploymentId === selectedDeploymentId)
    )
      return;
    onSelectedDeploymentChange(rows[0]?.deploymentId || "");
  }, [rows, selectedDeploymentId, onSelectedDeploymentChange]);

  useEffect(() => {
    if (selectedHostId && servers.some((row) => row.hostId === selectedHostId))
      return;
    onSelectedHostChange(servers[0]?.hostId || "");
  }, [servers, selectedHostId, onSelectedHostChange]);

  const placementLocked =
    !!selected &&
    intents.some(
      (intent) =>
        (intent.operation === "ReconcileDeploymentPlacement" ||
          intent.operation === "ReconcileHostScopedDeploymentPlacement") &&
        intent.deploymentId === selected.deploymentId,
    );
  const placementTarget = rows.find(
    (row) => row.deploymentId === placementDeploymentId,
  );

  return (
    <>
      <section className="title topology-title">
        <div>
          <h1>Топология</h1>
          <p>Экземпляры сервисов и их размещение в проекте.</p>
        </div>
        <button
          onClick={() => setDialog("add")}
          disabled={crudDisabled || !catalogReady || commandLimitReached}
          title={
            commandLimitReached
              ? "Достигнут общий лимит 16 изменений. Сохраните или отмените черновик."
              : undefined
          }
        >
          Добавить экземпляр
        </button>
      </section>

      <nav className="topology-tabs" aria-label="Представления топологии">
        <button
          className={activeTab === "services" ? "active" : "outline"}
          aria-selected={activeTab === "services"}
          onClick={() => onActiveTabChange("services")}
        >
          По сервисам
        </button>
        <button
          className={activeTab === "servers" ? "active" : "outline"}
          aria-selected={activeTab === "servers"}
          onClick={() => onActiveTabChange("servers")}
        >
          По серверам
        </button>
        <button
          className={activeTab === "entryPoints" ? "active" : "outline"}
          aria-selected={activeTab === "entryPoints"}
          onClick={() => onActiveTabChange("entryPoints")}
        >
          Точки входа
        </button>
      </nav>

      {backendError && <p className="field-error" role="alert">{backendError}</p>}
      {!catalogReady && (
        <section className="card topology-warning" role="status">
          <b>Каталог недоступен: новые экземпляры нельзя добавить.</b>
          <p>
            Сохранённые экземпляры остаются видимыми, защищённое удаление доступно.
            {catalog?.error?.message ? ` ${catalog.error.message}` : ""}
          </p>
        </section>
      )}

      {activeTab === "entryPoints" ? (
        <EntryPointsView
          managed={managed}
          catalog={catalog}
          intents={intents.filter(
            (intent): intent is EndpointIntent =>
              intent.operation === "CreateEndpointGroup" ||
              intent.operation === "UpdateEndpointGroup" ||
              intent.operation === "DeleteEndpointGroup" ||
              intent.operation === "SetServiceEndpointGroup" ||
              intent.operation === "ClearServiceEndpointGroup",
          )}
          providerIntents={intents.filter(
            (intent): intent is ProviderIntent =>
              intent.operation === "ReconcileEndpointProvider" ||
              intent.operation === "ClearEndpointProvider",
          )}
          deploymentIntents={intents.filter(
            (intent): intent is DeploymentIntent =>
              intent.operation === "CreateServiceDeployment" ||
              intent.operation === "DeleteServiceDeployment",
          )}
          preview={preview}
          verificationStatus={verificationStatus}
          busy={busy}
          disabled={crudDisabled}
          commandCount={commandCount}
          onAppend={onAppend}
        />
      ) : activeTab === "services" ? (
        <div className="topology-grid">
          <section className="card topology-list">
            <h2>Экземпляры сервисов</h2>
            <label>
              Поиск
              <input
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
                placeholder="ID или сервис"
              />
            </label>
            <div className="topology-list-scroll">
              {filteredRows.length === 0 ? (
                <p className="muted">
                  {rows.length === 0
                    ? "Экземпляров сервисов пока нет."
                    : "По фильтру ничего не найдено."}
                </p>
              ) : (
                filteredRows.map((row) => {
                  const service = catalogService(catalog, row.serviceType);
                  return (
                    <button
                      key={row.deploymentId}
                      className={`topology-row ${selectedDeploymentId === row.deploymentId ? "selected" : ""} ${row.state ? `draft-${row.state}` : ""}`}
                      onClick={() =>
                        onSelectedDeploymentChange(row.deploymentId)
                      }
                    >
                      <TopologyInstanceIcon />
                      <span className="topology-instance-copy">
                        <span className="topology-instance-heading">
                          <b>{row.deploymentId}</b>
                          {row.state && (
                            <TopologyStateChip state={row.state} compact />
                          )}
                        </span>
                        <span>{service?.displayName || row.serviceType}</span>
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </section>

          <section className="card topology-detail">
            <h2>Выбранный экземпляр</h2>
            {!selected ? (
              <p className="muted">Выберите или добавьте экземпляр сервиса.</p>
            ) : !selectedVisible ? (
              <p className="muted">
                Выбранный экземпляр скрыт фильтром. Очистите поиск, чтобы
                открыть подробности.
              </p>
            ) : (
              <>
                <dl className="topology-selected-facts">
                  <dt>ID</dt>
                  <dd>{selected.deploymentId}</dd>
                  <dt>Сервис</dt>
                  <dd>{serviceLabel(selectedService, selected.serviceType)}</dd>
                  <dt>Режим</dt>
                  <dd title={selected.mode}>
                    {modeLabel(selectedMode, selected.mode)}
                  </dd>
                  <dt>Размещение</dt>
                  <dd>
                    {selectedMode?.placementKind === "MEMBER_SCOPED"
                      ? "По экземплярам"
                      : selectedMode?.placementKind === "HOST_SCOPED"
                        ? "По серверам"
                        : "Недоступно без каталога"}
                  </dd>
                  <dt>Состояние</dt>
                  <dd>
                    <TopologyStateChip state={selected.state} />
                  </dd>
                </dl>
                <h3>Размещение на серверах</h3>
                {!selectedPlacement ? (
                  <p className="muted">Размещение ещё не задано.</p>
                ) : selectedPlacement.kind === "MEMBER_SCOPED" ? (
                  <div className="topology-placement-list">
                    {selectedPlacement.members.map((member) => (
                      <button
                        type="button"
                        className="topology-assignment topology-member-assignment"
                        key={member.memberId}
                        onClick={() =>
                          onConfigureMember(selected.deploymentId, member.memberId)
                        }
                        disabled={selected.state === "deleting"}
                        aria-label={`Настроить участника ${member.memberId} на сервере ${member.hostId}`}
                        title="Открыть настройки этого участника"
                      >
                        <span className="topology-assignment-host">
                          <b>{member.hostId}</b>
                          <small>{member.memberId}</small>
                        </span>
                        <span className="topology-role-chip">
                          {member.roles.join(", ") || "Без роли"}
                        </span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="topology-placement-list">
                    {selectedPlacement.hosts.map((host) => (
                      <article className="topology-assignment" key={host.hostId}>
                        <span className="topology-assignment-host">
                          <b>{host.hostId}</b>
                          {selectedMode?.requiresHostPriority && <small>Приоритет: {host.priority ?? "не задан"}</small>}
                        </span>
                        <span className="topology-role-chip">
                          {host.roles.join(", ") || "Без роли"}
                        </span>
                      </article>
                    ))}
                  </div>
                )}
                <div className="actions topology-actions">
                  <button
                    onClick={() => {
                      setPlacementHostContext("");
                      setPlacementDeploymentId(selected.deploymentId);
                      setDialog("placement");
                    }}
                    disabled={
                      crudDisabled ||
                      !!selected.state ||
                      placementLocked ||
                      commandLimitReached ||
                      (!catalogReady && !placements.has(selected.deploymentId))
                    }
                    title={
                      placementLocked
                        ? "Размещение этого экземпляра уже добавлено в текущий черновик."
                        : undefined
                    }
                  >
                    {placements.has(selected.deploymentId)
                      ? "Изменить размещение"
                      : "Добавить размещение"}
                  </button>
                  <button
                    className="outline"
                    onClick={() => onConfigureDeployment(selected.deploymentId)}
                    disabled={selected.state === "deleting"}
                    title={
                      selected.state === "deleting"
                        ? "Настройка недоступна для экземпляра, который будет удалён."
                        : "Открыть настройку сервиса."
                    }
                  >
                    Настроить экземпляр
                  </button>
                  <button
                    className="outline danger"
                    onClick={() => setDialog("delete")}
                    disabled={
                      crudDisabled || !!selected.state || commandLimitReached
                    }
                  >
                    Удалить экземпляр
                  </button>
                </div>
              </>
            )}
          </section>

          <section className="card topology-summary">
            <h2>Состояние топологии</h2>
            <dl>
              <dt>Экземпляры</dt>
              <dd>{rows.filter((row) => row.state !== "deleting").length}</dd>
              <dt>Черновик</dt>
              <dd>{commandCount} / 16 изменений</dd>
              <dt>Размещение</dt>
              <dd>Настраивается здесь</dd>
            </dl>
            <p className="muted">
              Размещение и роли задаются в проекте; итоговую проверку выполняет Core после сохранения.
            </p>
          </section>
        </div>
      ) : (
        <ByServersView
          servers={servers}
          rows={rows}
          placements={placements}
          selectedHostId={selectedHostId}
          onSelectedHostChange={onSelectedHostChange}
          onSelectedDeploymentChange={onSelectedDeploymentChange}
          onConfigureDeployment={onConfigureDeployment}
          onConfigureMember={onConfigureMember}
          onEdit={(deploymentId, hostId) => {
            onSelectedDeploymentChange(deploymentId);
            setPlacementHostContext(hostId);
            setPlacementDeploymentId(deploymentId);
            setDialog("placement");
          }}
          disabled={crudDisabled || commandLimitReached}
          placementLocked={(deploymentId) =>
            intents.some(
              (intent) =>
                (intent.operation === "ReconcileDeploymentPlacement" ||
                  intent.operation ===
                    "ReconcileHostScopedDeploymentPlacement") &&
                intent.deploymentId === deploymentId,
            )
          }
        />
      )}

      {commandCount > 0 && (
        <section className="card draft-actions">
          <p>
            Общий черновик: {commandCount} / 16. Файлы изменятся только после
            локального Review и общего сохранения.
          </p>
          <button className="outline" onClick={onDiscard} disabled={busy}>
            Отменить все изменения
          </button>
          <button onClick={onReview} disabled={busy}>
            Просмотреть изменения
          </button>
        </section>
      )}

      {dialog === "add" && (
        <AddDeploymentDialog
          services={catalog?.services || []}
          existingIDs={new Set(rows.map((row) => row.deploymentId))}
          busy={busy}
          onClose={() => setDialog(null)}
          onAppend={async (intent) => {
            const accepted = await onAppend(intent);
            if (accepted) {
              onSelectedDeploymentChange(intent.deploymentId);
              setDialog(null);
            }
            return accepted;
          }}
        />
      )}

      {dialog === "delete" && selected && (
        <DeleteDeploymentDialog
          row={selected}
          busy={busy}
          onClose={() => setDialog(null)}
          onAppend={async (intent) => {
            const accepted = await onAppend(intent);
            if (accepted) setDialog(null);
            return accepted;
          }}
        />
      )}
      {dialog === "placement" && placementTarget && (
        <PlacementDialog
          row={placementTarget}
          mode={catalogMode(
            catalogService(catalog, placementTarget.serviceType),
            placementTarget.mode,
          )}
          placement={placements.get(placementTarget.deploymentId)}
          servers={servers}
          preferredHostId={placementHostContext}
          busy={busy}
          onClose={() => setDialog(null)}
          onAppend={async (intent) => {
            const accepted = await onAppend(intent);
            if (accepted) setDialog(null);
            return accepted;
          }}
        />
      )}
    </>
  );
}

function ByServersView({
  servers,
  rows,
  placements,
  selectedHostId,
  onSelectedHostChange,
  onSelectedDeploymentChange,
  onConfigureDeployment,
  onConfigureMember,
  onEdit,
  disabled,
  placementLocked,
}: {
  servers: ServerRow[];
  rows: DeploymentRow[];
  placements: Map<string, Placement>;
  selectedHostId: string;
  onSelectedHostChange: (id: string) => void;
  onSelectedDeploymentChange: (id: string) => void;
  onConfigureDeployment: (deploymentId: string) => void;
  onConfigureMember: (deploymentId: string, memberId: string) => void;
  onEdit: (deploymentId: string, hostId: string) => void;
  disabled: boolean;
  placementLocked: (deploymentId: string) => boolean;
}) {
  const selected = servers.find((server) => server.hostId === selectedHostId);
  const assignments = rows.flatMap((deployment) => {
    const placement = placements.get(deployment.deploymentId);
    if (placement?.kind === "MEMBER_SCOPED")
      return placement.members
        .filter((member) => member.hostId === selectedHostId)
        .map((member) => ({
          deployment,
          key: `member:${member.memberId}`,
          memberId: member.memberId,
          text: `${member.memberId}${member.roles.length ? ` · ${member.roles.join(", ")}` : ""}`,
        }));
    if (placement?.kind === "HOST_SCOPED")
      return placement.hosts
        .filter((host) => host.hostId === selectedHostId)
        .map((host) => ({
          deployment,
          key: `host:${host.hostId}`,
          memberId: "",
          text: host.roles.join(", ") || "без ролей",
        }));
    return [];
  });
  return (
    <div className="topology-grid topology-servers-grid">
      <section className="card topology-list">
        <h2>Серверы</h2>
        <div className="topology-list-scroll">
          {servers.map((server) => (
            <button
              key={server.hostId}
              className={`topology-row ${server.hostId === selectedHostId ? "selected" : ""} ${server.state ? `draft-${server.state}` : ""}`}
              onClick={() => onSelectedHostChange(server.hostId)}
            >
              <TopologyServerIcon />
              <span className="topology-instance-copy">
                <span className="topology-instance-heading">
                  <b>{server.hostId}</b>
                  {server.state && (
                    <TopologyStateChip state={server.state} compact />
                  )}
                </span>
                <span>{server.label}</span>
              </span>
            </button>
          ))}
        </div>
      </section>
      <section className="card topology-detail">
        <h2>Размещение на сервере</h2>
        {!selected ? (
          <p className="muted">Добавьте сервер или выберите его в списке.</p>
        ) : selected.state === "deleting" ? (
          <p className="muted">
            Сервер будет удалён и не предлагается для нового размещения.
          </p>
        ) : (
          <>
            <div className="topology-list-scroll">
              {assignments.length === 0 ? (
                <p className="muted">На этом сервере пока нет размещений.</p>
              ) : (
                assignments.map(({ deployment, key, memberId, text }) => (
                  <article
                    className="topology-assignment"
                    key={`${deployment.deploymentId}:${key}`}
                  >
                    <div className="topology-assignment-info">
                      <b>{deployment.deploymentId}</b>
                      <span>{text}</span>
                    </div>
                    <div className="topology-assignment-actions">
                      <button
                        aria-label={`Изменить размещение ${deployment.deploymentId} на сервере ${selected.hostId}`}
                        onClick={() => {
                          onSelectedDeploymentChange(deployment.deploymentId);
                          onEdit(deployment.deploymentId, selected.hostId);
                        }}
                        disabled={
                          disabled ||
                          !!deployment.state ||
                          placementLocked(deployment.deploymentId)
                        }
                      >
                        Изменить
                      </button>
                      <button
                        className="outline"
                        aria-label={memberId
                          ? `Настроить участника ${memberId} на сервере ${selected.hostId}`
                          : `Настроить сервис ${deployment.deploymentId}`}
                        onClick={() => memberId
                          ? onConfigureMember(deployment.deploymentId, memberId)
                          : onConfigureDeployment(deployment.deploymentId)}
                        disabled={deployment.state === "deleting"}
                      >
                        {memberId ? "Настроить участника" : "Настроить сервис"}
                      </button>
                    </div>
                  </article>
                ))
              )}
            </div>
            <label className="topology-add-placement">
              Добавить размещение
              <select
                aria-label="Deployment для размещения"
                defaultValue=""
                onChange={(event) => {
                  const deploymentId = event.target.value;
                  if (deploymentId) {
                    onSelectedDeploymentChange(deploymentId);
                    onEdit(deploymentId, selected.hostId);
                    event.currentTarget.value = "";
                  }
                }}
                disabled={disabled}
              >
                <option value="">Выберите экземпляр сервиса</option>
                {rows
                  .filter(
                    (row) => !row.state && !placements.has(row.deploymentId),
                  )
                  .map((deployment) => (
                    <option
                      key={deployment.deploymentId}
                      value={deployment.deploymentId}
                    >
                      {deployment.deploymentId}
                    </option>
                  ))}
              </select>
            </label>
          </>
        )}
      </section>
      <section className="card topology-summary">
        <h2>Сводка</h2>
        <dl>
          <dt>Сервер</dt>
          <dd>{selected?.hostId || "—"}</dd>
          <dt>Адрес</dt>
          <dd>{selected?.label.split(" · ").slice(1).join(" · ") || "—"}</dd>
          <dt>Размещений</dt>
          <dd>{assignments.length}</dd>
        </dl>
        <p className="muted">
          Настраивайте размещение и параметры сервиса или участника в центральном
          списке.
        </p>
      </section>
    </div>
  );
}

function normalizedMemberBase(serviceType: string, suffixLength: number) {
  const normalized = serviceType
    .toLowerCase()
    .replace(/[_.]/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-+|-+$/g, "");
  return normalized.slice(0, Math.max(0, 63 - suffixLength));
}

function candidateMemberId(serviceType: string, members: MemberRow[]) {
  const used = new Set(members.map((member) => member.memberId));
  for (let n = 1; n < 10000; n += 1) {
    const suffix = `-${n}`;
    const base = normalizedMemberBase(serviceType, suffix.length);
    if (!base) return "";
    const candidate = `${base}${suffix}`;
    if (!used.has(candidate)) return candidate;
  }
  return "";
}

function PlacementDialog({
  row,
  mode,
  placement,
  servers,
  preferredHostId,
  busy,
  onClose,
  onAppend,
}: {
  row: DeploymentRow;
  mode: CatalogMode | undefined;
  placement: Placement | undefined;
  servers: ServerRow[];
  preferredHostId: string;
  busy: boolean;
  onClose: () => void;
  onAppend: (intent: PlacementIntent) => Promise<boolean>;
}) {
  type DraftRow = HostRow & { memberId: string; key: number };
  const dialog = useRef<HTMLDialogElement>(null);
  const [rows, setRows] = useState<DraftRow[]>(() => {
    if (placement?.kind === "MEMBER_SCOPED")
      return placement.members.map((item, key) => ({ ...item, key }));
    return (placement?.hosts || []).map((item, key) => ({
      ...item,
      memberId: "",
      key,
    }));
  });
  const nextKey = useRef(rows.length);
  const [removed, setRemoved] = useState<{
    item: DraftRow;
    index: number;
  } | null>(null);
  const [error, setError] = useState("");
  const [invalid, setInvalid] = useState<{
    field: string;
    message: string;
  } | null>(null);
  const memberScoped = mode?.placementKind === "MEMBER_SCOPED";
  const hostScoped = mode?.placementKind === "HOST_SCOPED";
  const available =
    memberScoped || (hostScoped && mode?.requiresHostPriority != null);
  const priority = hostScoped && mode?.requiresHostPriority === true;
  const roles = mode?.roles || [];
  const selectable = servers.filter((server) => server.state !== "deleting");
  const usedHosts = new Set(rows.map((item) => item.hostId));
  const eligible = memberScoped
    ? selectable
    : selectable.filter((server) => !usedHosts.has(server.hostId));

  useEffect(() => {
    const element = dialog.current!;
    const trigger = document.activeElement;
    if (typeof element.showModal === "function") element.showModal();
    else element.setAttribute("open", "");
    return () => {
      if (typeof element.close === "function") element.close();
      if (trigger instanceof HTMLElement && trigger.isConnected)
        trigger.focus();
    };
  }, []);

  function addRow() {
    const host =
      eligible.find((server) => server.hostId === preferredHostId) ||
      eligible[0];
    if (!host) return;
    setRows([
      ...rows,
      {
        key: nextKey.current++,
        hostId: host.hostId,
        roles: [],
        memberId: memberScoped ? candidateMemberId(row.serviceType, rows) : "",
      },
    ]);
    setRemoved(null);
  }
  function update(key: number, patch: Partial<HostRow & { memberId: string }>) {
    setRows((current) =>
      current.map((item) => (item.key === key ? { ...item, ...patch } : item)),
    );
    setInvalid(null);
    setError("");
  }
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const seen = new Set<string>();
    const fail = (field: string, message: string) => {
      setInvalid({ field, message });
      const input = event.currentTarget.elements.namedItem(field);
      if (input instanceof HTMLElement) input.focus();
    };
    for (const item of rows) {
      if (memberScoped && !/^[a-z0-9][a-z0-9-]{0,62}$/.test(item.memberId))
        return fail(
          "id-" + item.key,
          "Введите ID длиной до 63 символов: строчные латинские буквы, цифры и дефис.",
        );
      if (!selectable.some((server) => server.hostId === item.hostId))
        return fail("host-" + item.key, "Выберите доступный сервер.");
      const id = memberScoped ? item.memberId : item.hostId;
      if (seen.has(id))
        return fail(
          (memberScoped ? "id-" : "host-") + item.key,
          memberScoped
            ? "Этот ID экземпляра уже используется."
            : "Этот сервер уже добавлен.",
        );
      seen.add(id);
      if (
        priority &&
        (item.priority == null ||
          !Number.isInteger(item.priority) ||
          item.priority < 1 ||
          item.priority > 254)
      )
        return fail("priority-" + item.key, "Введите целое число от 1 до 254.");
    }
    const intent: PlacementIntent = memberScoped
      ? {
          operation: "ReconcileDeploymentPlacement",
          deploymentId: row.deploymentId,
          members: rows.map(({ memberId, hostId, roles }) => ({
            memberId,
            hostId,
            roles,
          })),
        }
      : {
          operation: "ReconcileHostScopedDeploymentPlacement",
          deploymentId: row.deploymentId,
          hosts: rows.map((item) => ({
            hostId: item.hostId,
            roles: item.roles,
            ...(priority ? { priority: item.priority } : {}),
          })),
        };
    if (!(await onAppend(intent)))
      setError("Размещение не добавлено в общий черновик.");
  }

  const fieldProps = (name: string) => ({
    name,
    "aria-invalid": invalid?.field === name || undefined,
    "aria-describedby":
      invalid?.field === name ? "placement-field-error" : undefined,
  });
  const fieldError = (name: string) =>
    invalid?.field === name && (
      <small id="placement-field-error" className="field-error" role="alert">
        {invalid.message}
      </small>
    );
  return (
    <dialog
      ref={dialog}
      className="placement-editor"
      aria-labelledby="placement-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <form
        noValidate
        onSubmit={available ? submit : (event) => event.preventDefault()}
      >
        <div className="placement-titlebar">
          <h2 id="placement-title">
            {available
              ? `Размещение ${row.deploymentId}`
              : "Размещение недоступно"}
          </h2>
          <button
            type="button"
            className="placement-icon"
            aria-label="Закрыть"
            disabled={busy}
            onClick={onClose}
          >
            ×
          </button>
        </div>
        <div className="placement-body">
          {available ? (
            <>
              <table className="placement-table">
                <thead>
                  <tr>
                    {memberScoped && <th scope="col">ID экземпляра</th>}
                    <th scope="col">Сервер</th>
                    {roles.length > 0 && <th scope="col">Роли</th>}
                    {priority && <th scope="col">Приоритет</th>}
                    <th scope="col" aria-label="Действия" />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((item, index) => (
                    <tr key={item.key}>
                      {memberScoped && (
                        <td data-label="ID экземпляра">
                          <input
                            aria-label={`ID экземпляра ${index + 1}`}
                            {...fieldProps("id-" + item.key)}
                            value={item.memberId}
                            onChange={(event) =>
                              update(item.key, { memberId: event.target.value })
                            }
                          />
                          {fieldError("id-" + item.key)}
                        </td>
                      )}
                      <td data-label="Сервер">
                        <select
                          aria-label={`Сервер ${index + 1}`}
                          {...fieldProps("host-" + item.key)}
                          value={item.hostId}
                          onChange={(event) =>
                            update(item.key, { hostId: event.target.value })
                          }
                        >
                          {!selectable.some(
                            (server) => server.hostId === item.hostId,
                          ) && (
                            <option value={item.hostId} disabled>
                              {item.hostId || "Выберите сервер"}
                            </option>
                          )}
                          {selectable.map((server) => (
                            <option key={server.hostId} value={server.hostId}>
                              {server.hostId}
                            </option>
                          ))}
                        </select>
                        {fieldError("host-" + item.key)}
                      </td>
                      {roles.length > 0 && (
                        <td data-label="Роли">
                          <div
                            className="placement-roles"
                            role="group"
                            aria-label={`Роли строки ${index + 1}`}
                          >
                            {roles.map((role) => (
                              <label key={role}>
                                <input
                                  type="checkbox"
                                  checked={item.roles.includes(role)}
                                  onChange={(event) =>
                                    update(item.key, {
                                      roles: event.target.checked
                                        ? [...item.roles, role]
                                        : item.roles.filter(
                                            (value) => value !== role,
                                          ),
                                    })
                                  }
                                />
                                {role}
                              </label>
                            ))}
                          </div>
                        </td>
                      )}
                      {priority && (
                        <td data-label="Приоритет">
                          <input
                            type="number"
                            aria-label={`Приоритет ${index + 1}`}
                            {...fieldProps("priority-" + item.key)}
                            min={1}
                            max={254}
                            required
                            placeholder="1–254"
                            value={item.priority ?? ""}
                            onChange={(event) =>
                              update(item.key, {
                                priority:
                                  event.target.value === ""
                                    ? undefined
                                    : event.target.valueAsNumber,
                              })
                            }
                          />
                          {fieldError("priority-" + item.key)}
                        </td>
                      )}
                      <td className="placement-delete">
                        <button
                          type="button"
                          className="placement-icon"
                          aria-label={`Удалить строку ${index + 1}`}
                          title="Удалить строку"
                          onClick={() => {
                            setRemoved({ item, index });
                            setRows(
                              rows.filter((value) => value.key !== item.key),
                            );
                            setInvalid(null);
                          }}
                        >
                          <svg
                            width="18"
                            height="18"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="1.6"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            aria-hidden="true"
                          >
                            <path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 10v8m4-8v8" />
                          </svg>
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!rows.length && (
                <p>
                  {placement
                    ? "После применения у этого сервиса не останется размещений."
                    : selectable.length
                      ? "Размещение пока пусто."
                      : "Для размещения сначала добавьте сервер в проект."}
                </p>
              )}
              <div className="placement-row-actions">
                <button
                  type="button"
                  className="placement-link"
                  disabled={!eligible.length || busy}
                  onClick={addRow}
                >
                  <span aria-hidden="true">＋</span>{" "}
                  {memberScoped ? "Добавить экземпляр" : "Добавить сервер"}
                </button>
                {removed && (
                  <button
                    type="button"
                    className="placement-link"
                    onClick={() => {
                      const restored = [...rows];
                      restored.splice(removed.index, 0, removed.item);
                      setRows(restored);
                      setRemoved(null);
                    }}
                  >
                    Вернуть удалённую строку
                  </button>
                )}
              </div>
            </>
          ) : (
            <>
              <p>
                {hostScoped
                  ? "Обновите каталог проекта: для режима не указано требование к приоритету."
                  : "Для нового размещения требуется READY catalog."}
              </p>
              {placement && (
                <button
                  type="button"
                  className="outline"
                  disabled={busy}
                  onClick={async () => {
                    const accepted = await onAppend(
                      placement.kind === "MEMBER_SCOPED"
                        ? {
                            operation: "ReconcileDeploymentPlacement",
                            deploymentId: row.deploymentId,
                            members: [],
                          }
                        : {
                            operation: "ReconcileHostScopedDeploymentPlacement",
                            deploymentId: row.deploymentId,
                            hosts: [],
                          },
                    );
                    if (!accepted)
                      setError(
                        "Очистка размещения не добавлена в общий черновик.",
                      );
                  }}
                >
                  Очистить существующее размещение
                </button>
              )}
            </>
          )}
          {error && (
            <p className="field-error" role="alert">
              {error}
            </p>
          )}
        </div>
        <div className="placement-footer">
          <button
            type="button"
            className="outline"
            onClick={onClose}
            disabled={busy}
          >
            Отмена
          </button>
          {available && (
            <button type="submit" disabled={busy}>
              Применить к черновику
            </button>
          )}
        </div>
      </form>
    </dialog>
  );
}

function AddDeploymentDialog({
  services,
  existingIDs,
  busy,
  onClose,
  onAppend,
}: {
  services: CatalogService[];
  existingIDs: Set<string>;
  busy: boolean;
  onClose: () => void;
  onAppend: (
    intent: DeploymentIntent & { operation: "CreateServiceDeployment" },
  ) => Promise<boolean>;
}) {
  const [deploymentID, setDeploymentID] = useState("");
  const [serviceType, setServiceType] = useState(services[0]?.id || "");
  const selectedService = services.find(
    (service) => service.id === serviceType,
  );
  const [mode, setMode] = useState(selectedService?.modes[0]?.id || "");
  const [error, setError] = useState("");
  const selectedMode = selectedService?.modes.find((item) => item.id === mode);

  const selectService = (id: string) => {
    setServiceType(id);
    const next = services.find((service) => service.id === id);
    setMode(next?.modes[0]?.id || "");
    setError("");
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const id = deploymentID.trim();
    if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(id)) {
      setError("ID: 1–63 символа, строчные латинские буквы, цифры и дефис.");
      return;
    }
    if (existingIDs.has(id)) {
      setError(
        "Deployment с таким ID уже есть в сохранённом состоянии или черновике.",
      );
      return;
    }
    if (!serviceType || !mode) {
      setError("Выберите сервис и режим.");
      return;
    }
    const accepted = await onAppend({
      operation: "CreateServiceDeployment",
      deploymentId: id,
      serviceType,
      mode,
    });
    if (!accepted) setError("Изменение не добавлено в общий черновик.");
  };

  return (
    <div className="modal" role="presentation">
      <form className="card dialog topology-dialog" onSubmit={submit}>
        <h1>Добавить экземпляр сервиса</h1>
        <label>
          Технический ID экземпляра сервиса
          <input
            value={deploymentID}
            onChange={(event) => {
              setDeploymentID(event.target.value);
              setError("");
            }}
            required
            autoFocus
          />
        </label>
        <small className="muted">ID стабилен и не переименовывается.</small>
        <label>
          Сервис
          <select
            value={serviceType}
            onChange={(event) => selectService(event.target.value)}
          >
            {services.map((service) => (
              <option key={service.id} value={service.id}>
                {service.displayName} ({service.id})
              </option>
            ))}
          </select>
        </label>
        <label>
          Режим
          <select
            value={mode}
            onChange={(event) => setMode(event.target.value)}
          >
            {selectedService?.modes.map((item) => (
              <option key={item.id} value={item.id}>
                {item.displayName} ({item.id})
              </option>
            ))}
          </select>
        </label>
        {selectedMode && (
          <p className="topology-guidance">
            Размещение: <b>{selectedMode.placementKind === "MEMBER_SCOPED" ? "По экземплярам" : selectedMode.placementKind === "HOST_SCOPED" ? "По серверам" : "Неизвестный тип"}</b>
          </p>
        )}
        {error && (
          <p className="field-error" role="alert">
            {error}
          </p>
        )}
        <p className="muted">
          Размещение, группы точек входа и настройки сервиса здесь не создаются.
        </p>
        <div className="actions">
          <button
            type="button"
            className="outline"
            onClick={onClose}
            disabled={busy}
          >
            Отмена
          </button>
          <button type="submit" disabled={busy || services.length === 0}>
            Добавить в черновик
          </button>
        </div>
      </form>
    </div>
  );
}

function DeleteDeploymentDialog({
  row,
  busy,
  onClose,
  onAppend,
}: {
  row: DeploymentRow;
  busy: boolean;
  onClose: () => void;
  onAppend: (
    intent: DeploymentIntent & { operation: "DeleteServiceDeployment" },
  ) => Promise<boolean>;
}) {
  const [error, setError] = useState("");
  return (
    <div className="modal" role="presentation">
      <section
        className="card dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="delete-deployment-title"
      >
        <h1 id="delete-deployment-title">Удалить экземпляр сервиса</h1>
        <p>
          <b>{row.deploymentId}</b> будет удалён только после просмотра изменений
          и общего сохранения. Размещение и связанные ссылки автоматически
          не удаляются.
        </p>
        {error && (
          <p className="field-error" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button className="outline" onClick={onClose} disabled={busy}>
            Отмена
          </button>
          <button
            className="danger-button outline"
            disabled={busy}
            onClick={async () => {
              const accepted = await onAppend({
                operation: "DeleteServiceDeployment",
                deploymentId: row.deploymentId,
              });
              if (!accepted)
                setError("Удаление не добавлено в общий черновик.");
            }}
          >
            Удалить экземпляр
          </button>
        </div>
      </section>
    </div>
  );
}
