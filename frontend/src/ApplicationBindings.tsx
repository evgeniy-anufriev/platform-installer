import { useState, useRef, useEffect } from "react";
import { objectValue } from "./application-draft";

type Obj = Record<string, unknown>;
// Presentation filtering only. Core remains authoritative for compatibility.
export function connectionCandidates(
  bindings: Record<string, string[]>,
  deploymentTypes: Record<string, string>,
  providedConnections: string[],
) {
  const roleTypes: Record<string, string> = {
    postgres: "postgresql",
    postgresql: "postgresql",
    redis: "redis",
    sentinel: "redis",
    vault: "vault",
    kafka: "kafka",
    "schema-registry": "kafka",
    clickhouse: "clickhouse",
    sso: "application",
  };
  const result: Record<
    string,
    {
      deploymentRefs: string[];
      providedConnectionRefs: string[];
      kind?: string;
    }
  > = {};
  for (const [binding, names] of Object.entries(bindings)) {
    const types = names.map((name) => roleTypes[name]).filter(Boolean);
    if (!types.length) continue;
    result[binding] = {
      kind: types.every((type) => type === "application")
        ? "providedConnectionRef"
        : "deploymentRef",
      deploymentRefs: Object.keys(deploymentTypes).filter((id) =>
        types.every((type) => deploymentTypes[id] === type),
      ),
      providedConnectionRefs: types.every((type) => type === "application")
        ? providedConnections.filter((ref) => names.includes(ref.split("/")[1]))
        : [],
    };
  }
  return result;
}
type Choices = {
  candidates?: Record<
    string,
    {
      deploymentRefs: string[];
      providedConnectionRefs: string[];
      kind?: string;
    }
  >;
  hints: Record<string, string>;
  deployments: string[];
  profiles: string[];
  providedConnections?: string[];
  endpointGroups?: string[];
};

function bindingChoice(name: string, value: Obj, choices: Choices) {
  const {
    hints,
    candidates: filtered,
    profiles,
    endpointGroups = [],
  } = choices;
  const deployments = filtered?.[name]?.deploymentRefs ?? choices.deployments;
  const providedConnections =
    filtered?.[name]?.providedConnectionRefs ??
    choices.providedConnections ??
    [];
  const hint =
    name === "endpoint"
      ? "endpoint"
      : hints[name] === "pki"
        ? "pki"
        : (filtered?.[name]?.kind ?? hints[name]);
  const savedKind = Object.hasOwn(value, "providedConnectionRef")
    ? "providedConnectionRef"
    : Object.hasOwn(value, "profileRef")
      ? "profileRef"
      : Object.hasOwn(value, "deploymentRef")
        ? "deploymentRef"
        : undefined;
  const kind =
    hint === "endpoint"
      ? "endpointGroupRef"
      : hint === "pki"
        ? "profileRef"
        : hint === "providedConnectionRef"
          ? "providedConnectionRef"
          : hint === "deployment" || hint === "deploymentRef"
            ? "deploymentRef"
            : (savedKind ?? "deploymentRef");
  const candidates =
    kind === "endpointGroupRef"
      ? endpointGroups
      : kind === "providedConnectionRef"
        ? providedConnections
        : kind === "profileRef"
          ? profiles
          : deployments;
  return { kind, savedKind, candidates };
}

function withReference(value: Obj, kind: string, ref: string) {
  const next = { ...value };
  delete next.deploymentRef;
  delete next.profileRef;
  delete next.providedConnectionRef;
  const [libraryId, name] = ref.split("/");
  return {
    ...next,
    [kind]: kind === "providedConnectionRef" ? { libraryId, name } : ref,
  };
}

export function singleBindings(choices: Choices, value: Obj = {}) {
  const defaults: Obj = {};
  for (const key of new Set([
    ...Object.keys(choices.hints),
    ...Object.keys(value),
    "endpoint",
  ])) {
    const entry = objectValue(value[key]);
    const { kind, savedKind, candidates } = bindingChoice(key, entry, choices);
    if (
      candidates.length !== 1 ||
      !candidates[0] ||
      entry[kind] ||
      (savedKind && savedKind !== kind)
    )
      continue;
    defaults[key] = withReference(entry, kind, candidates[0]);
  }
  return defaults;
}

export function ApplicationBindings(
  props: Choices & {
    bindingsEdited?: boolean;
    endpointGroupRef?: string;
    onSaveEndpointGroup?: (ref: string) => Promise<boolean>;
    value: Obj;
    disabled: boolean;
    onSave: (value: Obj) => Promise<boolean>;
    onDirtyChange: (dirty: boolean) => void;
  },
) {
  const {
    value,
    hints,
    disabled,
    onSave,
    onDirtyChange,
    endpointGroupRef,
    onSaveEndpointGroup,
  } = props;
  const initialized = useRef(false);
  useEffect(() => {
    if (disabled || props.bindingsEdited || initialized.current) return;
    initialized.current = true;
    const defaults = singleBindings(props, value);
    if (endpointGroupRef || !onSaveEndpointGroup) delete defaults.endpoint;
    if (Object.keys(defaults).length) void onSave({ ...value, ...defaults });
  }, [disabled, props, value, endpointGroupRef, onSaveEndpointGroup, onSave]);
  const [name, setName] = useState("");
  const [added, setAdded] = useState<string[]>([]);
  const [adding, setAdding] = useState(false);
  const names = [
    ...new Set([...Object.keys(hints), ...Object.keys(value), ...added]),
  ].filter((name) => name !== "endpoint" || !onSaveEndpointGroup);
  return (
    <section className="application-bindings-table">
      <h3>Подключения библиотеки</h3>
      <p>
        Выберите сервис, предоставляемое подключение или TLS-профиль.
        Единственный вариант выбирается автоматически. Изменения сразу попадают
        в черновик.
      </p>
      <div
        className="application-connections-scroll"
        role="region"
        aria-label="Список подключений"
        tabIndex={0}
      >
        <table>
          <thead>
            <tr>
              <th>Подключение</th>
              <th>Тип</th>
              <th>Deployment / профиль</th>
              <th>Действия</th>
            </tr>
          </thead>
          <tbody>
            {onSaveEndpointGroup && (
              <BindingRow
                key={"library-endpoint:" + endpointGroupRef}
                name="Endpoint библиотеки"
                value={endpointGroupRef ? { endpointGroupRef } : {}}
                choice={bindingChoice("endpoint", {}, props)}
                disabled={disabled}
                selectedVault={false}
                onSave={(entry) =>
                  onSaveEndpointGroup(String(entry.endpointGroupRef ?? ""))
                }
                onRemove={() => onSaveEndpointGroup("")}
              />
            )}
            {names.map((key) => (
              <BindingRow
                key={key}
                name={key}
                selectedVault={key === "secrets"}
                value={objectValue(value[key])}
                choice={bindingChoice(key, objectValue(value[key]), props)}
                disabled={disabled}
                onSave={(entry) => onSave({ ...value, [key]: entry })}
                onRemove={() => {
                  const next = { ...value };
                  delete next[key];
                  return onSave(next);
                }}
              />
            ))}
          </tbody>
        </table>
      </div>
      {!adding ? (
        <button
          className="outline"
          disabled={disabled}
          onClick={() => setAdding(true)}
        >
          Добавить подключение
        </button>
      ) : (
        <div className="application-add-parameter">
          <label>
            Имя подключения
            <input
              value={name}
              disabled={disabled}
              onChange={(e) => {
                setName(e.target.value);
                onDirtyChange(!!e.target.value);
              }}
            />
          </label>
          <button
            className="outline"
            disabled={
              disabled || !name || names.includes(name) || name === "endpoint"
            }
            onClick={() => {
              setAdded((rows) => [...rows, name]);
              const { kind, candidates } = bindingChoice(name, {}, props);
              if (candidates.length === 1)
                void onSave({
                  ...value,
                  [name]: withReference({}, kind, candidates[0]),
                });
              setName("");
              setAdding(false);
              onDirtyChange(false);
            }}
          >
            Добавить
          </button>
          <button
            className="outline"
            disabled={disabled}
            onClick={() => {
              setName("");
              setAdding(false);
              onDirtyChange(false);
            }}
          >
            Отмена
          </button>
        </div>
      )}
    </section>
  );
}
function BindingRow({
  name,
  selectedVault,
  value,
  choice: { kind, savedKind, candidates },
  disabled,
  onSave,
  onRemove,
}: {
  name: string;
  selectedVault: boolean;
  value: Obj;
  choice: ReturnType<typeof bindingChoice>;
  disabled: boolean;
  onSave: (value: Obj) => Promise<boolean>;
  onRemove: () => Promise<boolean>;
}) {
  const ref =
    kind === "providedConnectionRef" && value.providedConnectionRef
      ? String(objectValue(value.providedConnectionRef).libraryId) +
        "/" +
        String(objectValue(value.providedConnectionRef).name)
      : String(value[kind] ?? "");
  return (
    <tr>
      <td>
        <strong>{name}</strong>{" "}
        {selectedVault && (
          <small className="application-vault-badge">Хранилище секретов</small>
        )}
      </td>
      <td>
        <select aria-label={"Тип подключения " + name} disabled value={kind}>
          <option value={kind}>
            {kind === "endpointGroupRef"
              ? "Группа точек входа"
              : kind === "profileRef"
                ? "TLS-профиль"
                : kind === "providedConnectionRef"
                  ? "Подключение приложения"
                  : "Сервис"}
          </option>
        </select>
        {savedKind && savedKind !== kind && (
          <small>
            Сохранённая привязка имеет другой тип. Выберите подключение заново.
          </small>
        )}
      </td>
      <td>
        <select
          aria-label={"Подключение " + name}
          disabled={disabled}
          value={ref}
          onChange={(e) => {
            if (e.target.value)
              void onSave(withReference(value, kind, e.target.value));
            else void onRemove();
          }}
        >
          <option value="">Не выбрано</option>
          {ref && !candidates.includes(ref) && (
            <option value={ref}>{ref} · недоступно в текущем проекте</option>
          )}
          {candidates.map((id) => (
            <option key={id}>{id}</option>
          ))}
        </select>
      </td>
      <td>
        <div className="row">
          <button
            className="outline"
            disabled={disabled || !Object.keys(value).length}
            onClick={() => void onRemove()}
          >
            Сбросить
          </button>
        </div>
      </td>
    </tr>
  );
}
