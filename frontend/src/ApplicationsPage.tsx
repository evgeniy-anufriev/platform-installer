import { secretTooLong, secretLimitMessage } from "./input-limits";
import settingsSchema from "../../contracts/application-libraries/v1alpha1/settings.schema.json";
import { ApplicationProvidedConnections } from "./ApplicationProvidedConnections";
import { type ApplicationSecretSession } from "./ApplicationRuntimeSecretField";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApplicationLibraryResources } from "./ApplicationLibraryResources";
import { ApplicationTopicBindings } from "./ApplicationTopicBindings";
import { ApplicationPorts, type PortSource } from "./ApplicationPorts";
import { ApplicationReadiness } from "./ApplicationReadiness";
import { ApplicationRegistryCredentials } from "./ApplicationRegistryCredentials";
import {
  ApplicationBindings,
  connectionCandidates,
  singleBindings,
} from "./ApplicationBindings";
import { ApplicationSecretBindings } from "./ApplicationSecretBindings";
import { ApplicationCredentials } from "./ApplicationCredentials";
import { ApplicationValueFields } from "./ApplicationValueFields";
import { ApplicationFileSettings } from "./ApplicationFileSettings";
import { ApplicationPackageImport } from "./ApplicationPackageImport";
import type {
  OpenResult,
  ProjectBackend,
  RuntimeSecretDescriptorOperation,
  RuntimeSecretValuesInput,
} from "./backend";
import {
  RuntimeSecretStatus,
  useRuntimeSecretStatuses,
} from "./RuntimeSecretStatus";
import "./applications.css";

import {
  applicationDraft,
  objectValue,
  type ApplicationIntent,
  type ObjectValue,
} from "./application-draft";
export {
  isApplicationIntent,
  type ApplicationIntent,
} from "./application-draft";

export function ApplicationsPage({
  managed,
  snapshot,
  intents,
  busy,
  onAppend,
  onAmend,
  onReview,
  onInstallation,
  onDirtyChange,
  loadSecrets,
  loadPendingSecrets,
  saveSecrets,
  loadSecretAvailability,
  loadSecretStatuses,
  executionContextKey = "",
  choosePackage,
  onImport,
  draftActive,
  backendError,
  importCompleted = false,
}: {
  choosePackage?: () => Promise<string>;
  onImport: (
    source: string,
    kind: string,
    name: string,
    version: string,
    digest: string,
  ) => Promise<boolean>;
  draftActive: boolean;
  backendError?: string;
  importCompleted?: boolean;
  onProviderSecrets?: (deploymentId: string) => void;
  loadSecrets?: () => Promise<RuntimeSecretDescriptorOperation>;
  loadPendingSecrets?: (context: {
    applicationLibrary: string;
    applicationSlot?: string;
  }) => Promise<RuntimeSecretDescriptorOperation>;
  saveSecrets?: (input: RuntimeSecretValuesInput) => Promise<void>;
  loadSecretAvailability?: () => Promise<RuntimeSecretDescriptorOperation>;
  loadSecretStatuses?: ProjectBackend["getRuntimeSecretStatuses"];
  executionContextKey?: string;
  managed: OpenResult["managed"];
  snapshot: OpenResult["snapshot"];
  intents: ApplicationIntent[];
  busy: boolean;
  onAppend: (intent: ApplicationIntent) => Promise<boolean>;
  onAmend: (
    previous: ApplicationIntent,
    replacement: ApplicationIntent | null,
  ) => Promise<boolean>;
  onReview: () => void;
  onInstallation: () => void;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const { libraries, placements, libraryEndpointGroups } = applicationDraft(
    managed,
    intents,
  );
  const packages = objectValue(managed?.applicationPackages);
  const [selected, setSelected] = useState("");
  const [slot, setSlot] = useState("");
  const [tab, setTab] = useState("Общее");
  const [search, setSearch] = useState("");
  const [formEpoch, setFormEpoch] = useState(0);
  const [addingEnvironment, setAddingEnvironment] = useState(false);
  const [create, setCreate] = useState(false);
  const [id, setId] = useState("");
  const [ref, setRef] = useState("");
  const [runtime, setRuntime] = useState("");
  const runtimeOptions = Object.entries(managed?.deployments ?? {})
    .filter(([, row]) => row.serviceType === "docker")
    .map(([key]) => key);
  const selectedRuntime =
    runtime || (runtimeOptions.length === 1 ? runtimeOptions[0] : "");
  const [local, setLocal] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState<Set<string>>(new Set());
  const [error, setError] = useState("");
  const [secretStatusVersion, setSecretStatusVersion] = useState(0);
  const listSecretStatuses = useRuntimeSecretStatuses(
    loadSecretStatuses,
    "applications",
    managed,
    secretStatusVersion,
    executionContextKey,
  )?.applications;
  // One public descriptor query per saved revision and execution context.
  // A fresh query intentionally invalidates attached service inputs on the backend.
  const secretDescriptors = useRef<
    { context: string; operation: RuntimeSecretDescriptorOperation } | undefined
  >(undefined);
  const descriptorContext = JSON.stringify([
    managed?.projectRevision,
    executionContextKey,
  ]);
  const secretScope = JSON.stringify([
    selected,
    slot,
    managed?.projectRevision,
    executionContextKey,
  ]);
  const [secretAvailability, setSecretAvailability] = useState<{
    value: RuntimeSecretDescriptorOperation;
    snapshot: OpenResult["snapshot"];
    scope: string;
  }>();
  const availabilityGeneration = useRef(0);
  const availabilityQueue = useRef<Promise<void>>(Promise.resolve());
  const secretDescriptorLoad = useRef<
    | {
        context: string;
        promise: Promise<RuntimeSecretDescriptorOperation>;
      }
    | undefined
  >(undefined);
  const loadApplicationSecrets = useCallback(async () => {
    if (
      secretDescriptors.current &&
      secretDescriptors.current.context === descriptorContext
    )
      return secretDescriptors.current.operation;
    const revision = managed?.projectRevision ?? "";
    if (secretDescriptorLoad.current?.context === descriptorContext)
      return secretDescriptorLoad.current.promise;
    const promise = loadSecrets!()
      .then((result) => {
        if (secretDescriptorLoad.current?.promise === promise) {
          secretDescriptors.current =
            result.status === "READY" && result.projectRevision === revision
              ? { context: descriptorContext, operation: result }
              : undefined;
        }
        return result;
      })
      .finally(() => {
        if (secretDescriptorLoad.current?.promise === promise)
          secretDescriptorLoad.current = undefined;
      });
    secretDescriptorLoad.current = { context: descriptorContext, promise };
    return promise;
  }, [loadSecrets, managed?.projectRevision, descriptorContext]);
  const refreshSecretAvailability = useCallback(() => {
    const generation = ++availabilityGeneration.current;
    const request = availabilityQueue.current
      .catch(() => {})
      .then(async () => {
        if (generation !== availabilityGeneration.current) return;
        try {
          const cached = secretDescriptors.current;
          const descriptors =
            cached?.context === descriptorContext
              ? cached.operation
              : undefined;
          const result = await loadSecretAvailability!();
          if (generation !== availabilityGeneration.current) return;
          setSecretAvailability(
            result.status === "READY" &&
              result.projectRevision === managed?.projectRevision &&
              descriptors?.status === "READY" &&
              result.descriptorSetFingerprint ===
                descriptors.descriptorSetFingerprint
              ? {
                  value: {
                    ...descriptors,
                    applicationSecretAvailability:
                      result.applicationSecretAvailability,
                  },
                  snapshot,
                  scope: secretScope,
                }
              : undefined,
          );
        } catch {
          if (generation === availabilityGeneration.current)
            setSecretAvailability(undefined);
        }
      });
    availabilityQueue.current = request;
    return request;
  }, [
    loadSecretAvailability,
    managed?.projectRevision,
    snapshot,
    secretScope,
    descriptorContext,
  ]);
  const saveCheckedSecrets = async (input: RuntimeSecretValuesInput) => {
    const values = [...Object.values(input.values), ...Object.values(input.applicationSourceValues ?? {})];
    if (values.some(value => !value || secretTooLong(value))) {
      const message = "Укажите непустое значение. " + secretLimitMessage;
      setError(message);
      throw new Error(message);
    }
    await saveSecrets!(input);
  };
  const saveApplicationSecrets = async (input: RuntimeSecretValuesInput) => {
    ++availabilityGeneration.current;
    setSecretAvailability(undefined);
    try {
      await saveCheckedSecrets(input);
      setSecretStatusVersion((version) => version + 1);
      if (loadSecretAvailability) await refreshSecretAvailability();
    } catch (error) {
      secretDescriptors.current = undefined;
      ++availabilityGeneration.current;
      setSecretAvailability(undefined);
      throw error;
    }
  };
  const childDirtyKeys = useRef(new Set<string>());
  const [childDirty, setChildDirty] = useState(false);
  const dirty = Object.keys(local).length > 0 || childDirty;
  const markChildDirty = (value: boolean, key = "active") => {
    if (value) childDirtyKeys.current.add(key);
    else childDirtyKeys.current.delete(key);
    setChildDirty(childDirtyKeys.current.size > 0);
    onDirtyChange(
      childDirtyKeys.current.size > 0 || Object.keys(local).length > 0,
    );
  };
  const library = libraries[selected] ?? {};
  const placementHosts = new Set(
    managed?.deployments[String(library.runtimeRef)]?.serviceType === "docker"
      ? [...(managed.hostPlacements ?? []), ...(managed.memberPlacements ?? [])]
          .filter((row) => row.deploymentId === library.runtimeRef)
          .map((row) => row.hostId)
      : [],
  );
  const availablePlacementHosts = Object.keys(managed?.servers ?? {}).filter(
    (host) => placementHosts.has(host),
  );
  const packageDefinition = (kind: string, reference: unknown) =>
    objectValue(
      objectValue(packages[kind + ":" + String(reference)]).definition,
    );
  const definition = packageDefinition("library", library.libraryRef);
  const scenarioMetadata = objectValue(
    packages["library:" + String(library.libraryRef)],
  ).userScenarios;
  const scenarios = Array.isArray(scenarioMetadata)
    ? scenarioMetadata
        .map(objectValue)
        .filter((item) => typeof item.setting === "string")
    : [];
  const libraryParameters = objectValue(
    objectValue(library.overrides).parameters,
  );
  const resourceDefaults = (provider: string, section: string): ObjectValue => {
    const defaults = (value: unknown) =>
      objectValue(objectValue(objectValue(value)[provider])[section]);
    const packaged = defaults(definition.resource_defaults);
    const instance = defaults(library.resource_defaults);
    return Object.fromEntries(
      [...new Set([...Object.keys(packaged), ...Object.keys(instance)])].map(
        (id) => [
          id,
          { ...objectValue(packaged[id]), ...objectValue(instance[id]) },
        ],
      ),
    );
  };
  const declaredConnections = (
    value: unknown,
    source = definition,
  ): ObjectValue =>
    Array.isArray(value)
      ? Object.fromEntries(
          value.map((key) => [
            String(key),
            objectValue(objectValue(source.connections)[String(key)]),
          ]),
        )
      : objectValue(value);
  const recipe = objectValue(definition.slots);
  const bindingChoices = (
    definition: ObjectValue,
    providedConnections: string[],
  ) => {
    const bindingHints: Record<string, string> = {};
    const bindingConnectionNames: Record<string, string[]> = {};
    const declareConnection = (connectionName: string, connection: unknown) => {
      const name = objectValue(connection).library_binding;
      if (typeof name === "string") {
        bindingHints[name] = "deployment";
        (bindingConnectionNames[name] ??= []).push(connectionName);
      }
    };
    for (const [name, connection] of Object.entries(
      objectValue(definition.connections),
    )) {
      declareConnection(name, connection);
    }
    for (const raw of Object.values(objectValue(definition.slots))) {
      const def = packageDefinition(
        "application",
        objectValue(raw).applicationRef,
      );
      for (const [name, connection] of Object.entries(
        declaredConnections(def.connections, definition),
      )) {
        declareConnection(name, connection);
      }
    }
    for (const raw of Object.values(objectValue(definition.shared_secrets))) {
      const source = objectValue(objectValue(raw).source);
      if (source.kind === "pki_credential" && typeof source.binding === "string")
        bindingHints[source.binding] = "pki";
    }
    return {
      hints: bindingHints,
      candidates: connectionCandidates(
        bindingConnectionNames,
        Object.fromEntries(
          Object.entries(managed?.deployments ?? {}).map(([id, row]) => [
            id,
            row.serviceType,
          ]),
        ),
        providedConnections,
      ),
      deployments: Object.keys(managed?.deployments ?? {}),
      profiles: Object.keys(managed?.pki?.tlsProfiles ?? {}),
      endpointGroups: Object.keys(managed?.endpointGroups ?? {}),
      providedConnections,
    };
  };
  const slotDefinition = objectValue(recipe[slot]);
  const appDefinition = packageDefinition(
    "application",
    slotDefinition.applicationRef,
  );
  const appConnections = declaredConnections(appDefinition.connections);
  const defaults = objectValue(appDefinition.defaults);
  const authored = objectValue(objectValue(library.applications)[slot]);
  const overrides = objectValue(authored.overrides);
  const change = (key: string, value: string) => {
    setLocal((v) => ({ ...v, [key]: value }));
    onDirtyChange(true);
  };
  const clearLocal = () => {
    setAddingEnvironment(false);
    setLocal({});
    setEditing(new Set());
    setChildDirty(false);
    childDirtyKeys.current.clear();
    setFormEpoch((v) => v + 1);
    onDirtyChange(false);
  };
  const navigate = (next: () => void) => {
    if (
      dirty &&
      !window.confirm(
        "Отбросить несохранённый ввод формы? Изменения, уже добавленные в черновик проекта, сохранятся.",
      )
    )
      return;
    clearLocal();
    setError("");
    next();
  };
  const send = async (c: ApplicationIntent) => {
    const pendingCreate =
      c.operation === "UpdateApplicationLibraryDeployment"
        ? intents.find(
            (p) =>
              p.deploymentId === c.deploymentId &&
              p.operation === "CreateApplicationLibraryDeployment",
          )
        : undefined;
    const previous =
      pendingCreate ??
      [...intents]
        .reverse()
        .find(
          (p) =>
            p.deploymentId === c.deploymentId &&
            p.entityId === c.entityId &&
            p.hostId === c.hostId &&
            p.setting === c.setting &&
            p.property === c.property &&
            p.operation.replace(/^(Set|Remove|Clear)/, "") ===
              c.operation.replace(/^(Set|Remove|Clear)/, ""),
        );
    try {
      if (
        previous &&
        c.entity &&
        (c.operation === "UpdateApplicationLibraryDeployment" ||
          c.operation === "SetApplicationLibrarySlot")
      )
        c = { ...c, entity: { ...previous.entity, ...c.entity } };
      if (pendingCreate)
        c = { ...c, operation: "CreateApplicationLibraryDeployment" };
      const ok = previous ? await onAmend(previous, c) : await onAppend(c);
      if (ok) {
        setError("");
      }
      return ok;
    } catch {
      setError(
        "Не удалось добавить изменение. Проверьте состояние черновика и повторите.",
      );
      return false;
    }
  };
  const override = (
    setting: string,
    value: unknown,
    property?: string,
  ): ApplicationIntent => ({
    operation: "SetApplicationLibraryOverride",
    deploymentId: selected,
    entityId: slot,
    setting,
    ...(property ? { property } : {}),
    value,
  });
  const remove = (setting: string, property?: string): ApplicationIntent => ({
    operation: "RemoveApplicationLibraryOverride",
    deploymentId: selected,
    entityId: slot,
    setting,
    ...(property ? { property } : {}),
  });
  const clearField = (key: string, ok: boolean) => {
    if (!ok) return;
    const next = { ...local };
    delete next[key];
    setLocal(next);
    onDirtyChange(childDirty || Object.keys(next).length > 0);
  };
  const scalar = (
    key: string,
    label: string,
    defaultValue: unknown,
    authoredValue: unknown,
    save: (v: string) => Promise<boolean>,
    reset?: () => Promise<boolean>,
    type = "text",
  ) => (
    <div
      className={
        "application-field" +
        (key === "image" ? " application-image-field" : "")
      }
      key={key}
    >
      <div className="application-field-origin">
        <span>
          {authoredValue === undefined
            ? defaultValue === undefined
              ? "Не задано в пакете"
              : "Из пакета"
            : "Переопределено"}
        </span>
        <button
          className="application-link"
          type="button"
          disabled={busy}
          aria-label={`Переопределить: ${label}`}
          onClick={() => setEditing((current) => new Set(current).add(key))}
        >
          Переопределить
        </button>
      </div>
      <label>
        {label}
        {type === "multiline" ? (
          <textarea
            value={local[key] ?? String(authoredValue ?? defaultValue ?? "")}
            disabled={
              busy || (authoredValue === undefined && !editing.has(key))
            }
            onChange={(e) => change(key, e.target.value)}
          />
        ) : (
          <input
            type={type}
            placeholder={
              key.startsWith("port:") && defaultValue === undefined
                ? "См. источники портов"
                : undefined
            }
            min={type === "number" ? 1 : undefined}
            max={type === "number" ? 65535 : undefined}
            value={local[key] ?? String(authoredValue ?? defaultValue ?? "")}
            onChange={(e) => change(key, e.target.value)}
            disabled={
              busy || (authoredValue === undefined && !editing.has(key))
            }
          />
        )}
      </label>
      <small>
        {authoredValue !== undefined
          ? "Переопределено в экземпляре"
          : "Значение пакета · без вычисления Ansible"}
      </small>
      <div className="row">
        <button
          hidden={key === "image" && local[key] === undefined}
          disabled={
            busy ||
            local[key] === undefined ||
            (type === "number" &&
              (!Number.isInteger(Number(local[key])) ||
                Number(local[key]) < 1 ||
                Number(local[key]) > 65535))
          }
          onClick={() =>
            void save(local[key]).then((ok) => clearField(key, ok))
          }
        >
          В черновик
        </button>
        {reset && (
          <button
            className="outline"
            hidden={key === "image" && authoredValue === undefined}
            disabled={busy || authoredValue === undefined}
            onClick={() =>
              void reset().then((ok) => {
                clearField(key, ok);
                if (ok)
                  setEditing((current) => {
                    const next = new Set(current);
                    next.delete(key);
                    return next;
                  });
              })
            }
          >
            Сбросить к default
          </button>
        )}
      </div>
    </div>
  );
  const tabs = slot
    ? ["Основное", "Секреты", "Файлы", "Запуск", "Состояние"]
    : ["Общее", "Общие параметры", "Подключения", "Ресурсы и секреты"];
  const selectedTab = tabs.includes(tab) ? tab : tabs[0];
  const resolved = snapshot?.applicationLibraries?.libraries?.[selected];
  const freshSecrets =
    !busy &&
    !draftActive &&
    !dirty &&
    intents.length === 0 &&
    snapshot?.projectRevision === managed?.projectRevision;
  const editableSecretSession =
    !busy && !draftActive && !dirty && intents.length === 0;
  const pendingSecretContext = JSON.stringify([
    executionContextKey,
    selected,
    slot,
    managed?.projectRevision,
  ]);
  const [pendingAvailability, setPendingAvailability] = useState<{
    context: string;
    value: RuntimeSecretDescriptorOperation;
  }>();
  const pendingGeneration = useRef(0);
  const loadPendingApplicationSecrets = useCallback(async () => {
    const generation = ++pendingGeneration.current;
    const value = await loadPendingSecrets!({
      applicationLibrary: selected,
      applicationSlot: slot,
    });
    if (pendingGeneration.current === generation)
      setPendingAvailability({ context: pendingSecretContext, value });
    return value;
  }, [loadPendingSecrets, selected, slot, pendingSecretContext]);
  useEffect(() => {
    if (
      !loadPendingSecrets ||
      !editableSecretSession ||
      !["Секреты", "Подключения", "Ресурсы и секреты"].includes(selectedTab)
    )
      return;
    const refresh = () => {
      void loadPendingApplicationSecrets().catch(() =>
        setPendingAvailability(undefined),
      );
    };
    refresh();
    const interval = window.setInterval(refresh, 10000);
    return () => {
      ++pendingGeneration.current;
      window.clearInterval(interval);
    };
  }, [
    loadPendingSecrets,
    editableSecretSession,
    selectedTab,
    loadPendingApplicationSecrets,
  ]);
  // Selecting an authored reference must not depend on successful Core resolution.
  const providedConnectionChoices = Object.entries(libraries).flatMap(
    ([id, lib]) =>
      Object.keys(
        objectValue(
          packageDefinition("library", lib.libraryRef).provided_connections,
        ),
      ).map((name) => id + "/" + name),
  );
  const initialBindings = () => {
    const source = packageDefinition("library", ref);
    const provided = [
      ...providedConnectionChoices,
      ...Object.keys(objectValue(source.provided_connections)).map(
        (name) => id + "/" + name,
      ),
    ];
    const bindings = singleBindings(bindingChoices(source, provided));
    return Object.keys(bindings).length ? { bindings } : {};
  };
  const secretContext = JSON.stringify([
    selected,
    slot,
    managed?.projectRevision,
    freshSecrets,
  ]);
  useEffect(() => {
    ++availabilityGeneration.current;
    if (
      !["Секреты", "Подключения", "Ресурсы и секреты"].includes(selectedTab) ||
      !!loadPendingSecrets ||
      !freshSecrets ||
      !loadSecrets ||
      !loadSecretAvailability
    )
      return;
    let active = true;
    let pending = false;
    const refresh = async () => {
      if (!active || pending) return;
      pending = true;
      try {
        await refreshSecretAvailability();
      } finally {
        pending = false;
      }
    };
    // Descriptor discovery is an explicit context-entry operation, never a poll.
    void loadApplicationSecrets()
      .then(() => {
        if (active) void refresh();
      })
      .catch(() => {
        if (active) setSecretAvailability(undefined);
      });
    const interval = window.setInterval(() => void refresh(), 10000);
    window.addEventListener("focus", refresh);
    return () => {
      active = false;
      ++availabilityGeneration.current;
      window.clearInterval(interval);
      window.removeEventListener("focus", refresh);
    };
  }, [
    secretContext,
    slot,
    selectedTab,
    freshSecrets,
    loadSecrets,
    loadPendingSecrets,
    loadSecretAvailability,
    loadApplicationSecrets,
    refreshSecretAvailability,
  ]);
  const resolvedSecretAccounts = freshSecrets
    ? objectValue(
        Object.values(resolved?.instances ?? {}).find(
          (instance) => instance.slotId === slot,
        )?.credentialRequirements,
      )
    : {};
  const librarySecretSession: ApplicationSecretSession | undefined =
    (loadSecrets || loadPendingSecrets) && saveSecrets
      ? {
          projectRevision: managed?.projectRevision ?? "",
          contextKey: executionContextKey,
          libraryId: selected,
          pending: !!loadPendingSecrets,
          applicationSlot: slot,
          disabled: loadPendingSecrets
            ? !editableSecretSession
            : busy || !freshSecrets,
          availability: loadPendingSecrets
            ? pendingAvailability?.context === pendingSecretContext
              ? pendingAvailability.value
              : undefined
            : freshSecrets &&
                secretAvailability &&
                secretAvailability?.snapshot === snapshot &&
                secretAvailability.scope === secretScope
              ? secretAvailability.value
              : undefined,
          load: loadPendingSecrets
            ? loadPendingApplicationSecrets
            : loadApplicationSecrets,
          save: loadPendingSecrets
            ? async (input) => {
                await saveCheckedSecrets(input);
                setSecretStatusVersion((version) => version + 1);
                await loadPendingApplicationSecrets();
              }
            : saveApplicationSecrets,
        }
      : undefined;
  const secretRefCounts: Record<string, number> = {};
  for (const resolvedLibrary of Object.values(
    snapshot?.applicationLibraries?.libraries ?? {},
  )) {
    for (const secret of Object.values(
      objectValue(resolvedLibrary.sharedSecretRequirements),
    )) {
      const source = objectValue(objectValue(secret).source);
      if (
        source.kind === "runtime_secret_ref" &&
        typeof source.ref === "string"
      )
        secretRefCounts[source.ref] = (secretRefCounts[source.ref] ?? 0) + 1;
    }
    for (const instance of Object.values(resolvedLibrary.instances ?? {})) {
      for (const account of Object.values(
        objectValue(instance.credentialRequirements),
      )) {
        for (const credential of Object.values(
          objectValue(objectValue(account).credentials),
        )) {
          const source = objectValue(objectValue(credential).source);
          if (
            source.kind === "runtime_secret_ref" &&
            typeof source.ref === "string"
          )
            secretRefCounts[source.ref] =
              (secretRefCounts[source.ref] ?? 0) + 1;
        }
      }
    }
  }
  const resolvedTopics =
    !draftActive && snapshot?.projectRevision === managed?.projectRevision
      ? objectValue(resolved?.topics)
      : {};
  const resolvedResources =
    !draftActive && snapshot?.projectRevision === managed?.projectRevision
      ? objectValue(resolved?.resources)
      : {};
  const [baselineHost, setBaselineHost] = useState("");
  const resolvedInstance = Object.values(resolved?.instances ?? {}).find(
    (instance) => instance.slotId === slot,
  );
  const instancePlacements = resolvedInstance?.placements ?? {};
  const hosts = Object.keys(instancePlacements);
  const selectedBaselineHost = hosts.includes(baselineHost)
    ? baselineHost
    : hosts[0];
  const inherited = objectValue(
    objectValue(instancePlacements[selectedBaselineHost]).inherited,
  );
  const commonActive =
    slotDefinition.inherit_defaults !== false &&
    (Object.keys(objectValue(definition.defaults)).length > 0 ||
      Object.keys(objectValue(library.overrides)).length > 0);
  const freshBaseline =
    snapshot?.projectRevision === managed?.projectRevision &&
    !draftActive &&
    intents.length === 0 &&
    Object.keys(inherited).length > 0;
  const startupDefaults = freshBaseline
    ? inherited
    : commonActive
      ? {}
      : defaults;
  const portSources: PortSource[] = [
    { label: "Пакет приложения", ports: objectValue(defaults.ports) },
    {
      label: "Пакет библиотеки · " + slot,
      ports: objectValue(objectValue(slotDefinition.overrides).ports),
    },
    { label: "Экземпляр", ports: objectValue(overrides.ports) },
    ...Object.entries(placements)
      .filter(([, members]) => Object.hasOwn(members, selected))
      .map(([host, members]) => ({
        label: "Размещение · " + host,
        ports: objectValue(
          objectValue(objectValue(members[selected]).overrides).ports,
        ),
      })),
    ...Object.entries(resolved?.instances ?? {})
      .filter(([, instance]) => instance.slotId === slot)
      .flatMap(([, instance]) =>
        Object.entries(instance.placements ?? {}).map(([host, placement]) => ({
          label:
            "Core · " +
            host +
            " · " +
            (snapshot?.projectRevision ?? "последняя проверка"),
          ports: objectValue(placement.ports),
        })),
      ),
  ];
  const endpointSchema = settingsSchema.$defs.settings.properties;
  const tcpFields = endpointSchema.endpoints.properties.tcp.properties;
  const listenerPattern = new RegExp(tcpFields.listener.pattern);
  const listeners = [...new Set(portSources.flatMap(source => Object.keys(source.ports)))]
    .filter(name => name.length <= tcpFields.listener.maxLength && listenerPattern.test(name));
  const endpointControls = {
    enabled: { choices: ["false", "true"] },
    protocol: { choices: endpointSchema.endpoint.properties.protocol.enum },
    listener: { choices: listeners },
  };
  return (
    <section className="applications-page">
      <header className="page-heading">
        <div>
          <h1>Приложения</h1>
          <p>Пакеты, настройки экземпляров и подключения к сервисам</p>
        </div>
        <button className="outline" onClick={() => navigate(onInstallation)}>
          К плану установки
        </button>
      </header>
      {(error || backendError) && <p role="alert">{error || backendError}</p>}
      {importCompleted && (
        <p role="status">
          Пакет успешно импортирован и доступен для выбора при добавлении
          библиотеки или приложения. Чтобы добавить библиотеку, нажмите
          «Добавить библиотеку».
        </p>
      )}
      <div className="applications-layout">
        <aside className="application-list">
          <label>
            Поиск
            <input value={search} onChange={(e) => setSearch(e.target.value)} />
          </label>
          <button
            disabled={busy}
            onClick={() =>
              navigate(() => {
                setCreate(true);
                setSelected("");
                setSlot("");
              })
            }
          >
            Добавить библиотеку
          </button>
          <ApplicationPackageImport
            disabled={busy || draftActive || dirty}
            choose={choosePackage}
            review={onImport}
          />
          {Object.keys(libraries).length === 0 && (
            <p>Библиотеки ещё не добавлены.</p>
          )}
          {Object.entries(libraries)
            .filter(([key, row]) =>
              [
                key,
                String(row.libraryRef),
                ...Object.keys(objectValue(row.applications)),
              ]
                .join(" ")
                .toLocaleLowerCase()
                .includes(search.toLocaleLowerCase()),
            )
            .map(([key, row]) => (
              <div className="application-group" key={key}>
                <button
                  className="outline"
                  aria-current={selected === key && !slot ? "true" : undefined}
                  onClick={() =>
                    navigate(() => {
                      setSelected(key);
                      setSlot("");
                      setCreate(false);
                    })
                  }
                >
                  <strong>{key}</strong>
                  <small>{String(row.libraryRef)}</small>
                  <RuntimeSecretStatus
                    compact
                    present={listSecretStatuses?.[key]?.[""]}
                  />
                </button>
                {Object.keys(objectValue(row.applications)).map((name) => (
                  <button
                    className="outline application-slot"
                    key={name}
                    aria-current={
                      selected === key && slot === name ? "true" : undefined
                    }
                    onClick={() =>
                      navigate(() => {
                        setSelected(key);
                        setSlot(name);
                        setCreate(false);
                      })
                    }
                  >
                    <span>↳ {name}</span>
                    <RuntimeSecretStatus
                      compact
                      present={listSecretStatuses?.[key]?.[name]}
                    />
                  </button>
                ))}
              </div>
            ))}
        </aside>
        <article className="application-editor" key={formEpoch}>
          {create ? (
            <>
              <h2>Добавить библиотеку</h2>
              <label>
                ID библиотеки
                <input
                  value={id}
                  onChange={(e) => {
                    setId(e.target.value);
                    markChildDirty(true, "create");
                  }}
                />
              </label>
              <div className="row">
                <small>
                  По умолчанию — имя выбранной библиотеки. Можно изменить до
                  создания.
                </small>
                <button
                  type="button"
                  className="outline"
                  disabled={busy || !ref || id === ref.split("@")[0]}
                  onClick={() => {
                    setId(ref.split("@")[0]);
                    markChildDirty(true, "create");
                  }}
                >
                  Сбросить ID к имени библиотеки
                </button>
              </div>
              <label>
                Пакет
                <select
                  value={ref}
                  onChange={(e) => {
                    setRef(e.target.value);
                    if (!id || id === ref.split("@")[0])
                      setId(e.target.value.split("@")[0]);
                    markChildDirty(true, "create");
                  }}
                >
                  <option value="">Выберите пакет</option>
                  {Object.values(packages)
                    .map(objectValue)
                    .filter((p) => p.kind === "library")
                    .map((p) => (
                      <option key={String(p.ref)}>{String(p.ref)}</option>
                    ))}
                </select>
              </label>
              <label>
                Docker runtime
                <select
                  value={selectedRuntime}
                  onChange={(e) => {
                    setRuntime(e.target.value);
                    markChildDirty(true, "create");
                  }}
                >
                  <option value="">Выберите deployment</option>
                  {runtimeOptions.map((key) => (
                    <option key={key}>{key}</option>
                  ))}
                </select>
              </label>
              <p>Совместимость runtime и пакета проверяет Core.</p>
              <button
                disabled={busy || !id || !ref || !selectedRuntime}
                onClick={() =>
                  void send({
                    operation: "CreateApplicationLibraryDeployment",
                    deploymentId: id,
                    entity: {
                      libraryRef: ref,
                      ...initialBindings(),
                      runtimeRef: selectedRuntime,
                      applications: Object.fromEntries(
                        Object.entries(
                          objectValue(packageDefinition("library", ref).slots),
                        )
                          .filter(([, value]) =>
                            Object.hasOwn(
                              packages,
                              "application:" +
                                String(objectValue(value).applicationRef),
                            ),
                          )
                          .map(([name]) => [name, {}]),
                      ),
                    },
                  }).then((ok) => {
                    if (ok) {
                      markChildDirty(false, "create");
                      setSelected(id);
                      setCreate(false);
                    }
                  })
                }
              >
                В черновик
              </button>
            </>
          ) : !Object.hasOwn(libraries, selected) ? (
            <p>Выберите библиотеку или приложение.</p>
          ) : (
            <>
              <header>
                <div className="application-breadcrumb">
                  <button
                    className="application-link"
                    onClick={() =>
                      navigate(() => {
                        setSlot("");
                        setTab("Общее");
                      })
                    }
                  >
                    {selected}
                  </button>
                  {slot && <span> / {slot}</span>}
                </div>
                <h2>{slot || selected}</h2>
                {slot && typeof slotDefinition.applicationRef === "string" && (
                  <ApplicationPackageImport
                    key={slotDefinition.applicationRef}
                    applicationRef={slotDefinition.applicationRef}
                    disabled={busy || draftActive || dirty}
                    choose={choosePackage}
                    review={onImport}
                  />
                )}
                <small>
                  {String(
                    slot
                      ? (slotDefinition.applicationRef ?? "Пакет недоступен")
                      : library.libraryRef,
                  )}
                </small>
                {slot && (
                  <button
                    className="outline"
                    disabled={busy || !Object.keys(authored).length}
                    onClick={() => {
                      if (
                        window.confirm(
                          "Сбросить настройки экземпляра к пакету? Это не отключает приложение и не удаляет установленные ресурсы.",
                        )
                      )
                        void send({
                          operation: "SetApplicationLibrarySlot",
                          deploymentId: selected,
                          entityId: slot,
                          entity: {
                            overrides: {},
                            accounts: {},
                            credentials: {},
                          },
                        });
                    }}
                  >
                    Сбросить настройки
                  </button>
                )}
                <button
                  className="outline"
                  disabled={busy || dirty}
                  onClick={() => {
                    if (
                      !window.confirm(
                        slot
                          ? "Удалить экземпляр приложения из проекта? Установленные ресурсы и данные сохранятся."
                          : "Удалить экземпляр библиотеки со всеми приложениями и размещениями из проекта? Установленные ресурсы и данные сохранятся.",
                      )
                    )
                      return;
                    void send(
                      slot
                        ? {
                            operation: "RemoveApplicationLibrarySlot",
                            deploymentId: selected,
                            entityId: slot,
                          }
                        : {
                            operation: "DeleteApplicationLibraryWithPlacements",
                            deploymentId: selected,
                          },
                    ).then((ok) => {
                      if (!ok) return;
                      clearLocal();
                      setSlot("");
                      if (!slot) setSelected("");
                    });
                  }}
                >
                  {slot ? "Удалить приложение" : "Удалить библиотеку"}
                </button>
                {((slot && selectedTab === "Запуск") ||
                  (!slot && selectedTab === "Общие параметры")) && (
                  <button
                    className="outline"
                    disabled={busy || addingEnvironment}
                    onClick={() => setAddingEnvironment(true)}
                  >
                    Добавить параметр
                  </button>
                )}
                <nav className="application-tabs">
                  {tabs.map((t) => (
                    <button
                      key={t}
                      className="outline"
                      aria-pressed={selectedTab === t}
                      onClick={() => navigate(() => setTab(t))}
                    >
                      {t}
                    </button>
                  ))}
                </nav>
              </header>
              <div className="application-content">
                {!Object.keys(definition).length && (
                  <p role="alert">
                    Определение пакета недоступно. Существующие настройки
                    сохранены.
                  </p>
                )}
                {!slot && selectedTab === "Общее" && (
                  <>
                    <section className="application-library-overview">
                      <h3>Экземпляр библиотеки</h3>
                      {Object.keys(recipe).some(
                        (name) =>
                          !Object.hasOwn(
                            objectValue(library.applications),
                            name,
                          ),
                      ) && (
                        <label>
                          Добавить приложение
                          <select
                            aria-label="Добавить приложение"
                            value=""
                            disabled={busy || dirty}
                            onChange={(event) => {
                              const name = event.target.value;
                              if (name)
                                void send({
                                  operation: "SetApplicationLibrarySlot",
                                  deploymentId: selected,
                                  entityId: name,
                                  entity: {},
                                }).then((ok) => {
                                  if (ok) {
                                    setSlot(name);
                                    setTab("Общее");
                                  }
                                });
                            }}
                          >
                            <option value="">Выберите приложение</option>
                            {Object.keys(recipe)
                              .filter(
                                (name) =>
                                  !Object.hasOwn(
                                    objectValue(library.applications),
                                    name,
                                  ),
                              )
                              .map((name) => (
                                <option key={name}>{name}</option>
                              ))}
                          </select>
                        </label>
                      )}
                      <label>
                        ID экземпляра библиотеки
                        <input value={selected} readOnly />
                      </label>
                      <label>
                        Среда контейнеризации
                        <select
                          aria-label="Среда контейнеризации"
                          value={String(library.runtimeRef ?? "")}
                          disabled={busy}
                          onChange={(e) =>
                            void send({
                              operation: "UpdateApplicationLibraryDeployment",
                              deploymentId: selected,
                              entity: { runtimeRef: e.target.value },
                            })
                          }
                        >
                          <option value="">Выберите среду</option>
                          {!!library.runtimeRef &&
                            !Object.hasOwn(
                              managed?.deployments ?? {},
                              String(library.runtimeRef),
                            ) && (
                              <option value={String(library.runtimeRef)}>
                                {String(library.runtimeRef)} · недоступна
                              </option>
                            )}
                          {Object.entries(managed?.deployments ?? {})
                            .filter(
                              ([key, row]) =>
                                row.serviceType === "docker" ||
                                key === library.runtimeRef,
                            )
                            .map(([key]) => (
                              <option key={key}>{key}</option>
                            ))}
                        </select>
                      </label>
                      <div className="application-library-directory">
                        <label>
                          Каталог библиотеки
                          <input
                            aria-label="Каталог библиотеки"
                            defaultValue={String(
                              library.runtime_directory ?? "",
                            )}
                            key={
                              selected + String(library.runtime_directory ?? "")
                            }
                            placeholder={
                              resolved?.runtimeDirectory ||
                              "По умолчанию из пакета: ~/<ID библиотеки>"
                            }
                            disabled={busy}
                            onBlur={(e) => {
                              if (
                                e.target.value !==
                                String(library.runtime_directory ?? "")
                              )
                                void send({
                                  operation:
                                    "UpdateApplicationLibraryDeployment",
                                  deploymentId: selected,
                                  entity: { runtime_directory: e.target.value },
                                });
                            }}
                          />
                        </label>
                        <button
                          type="button"
                          className="outline"
                          disabled={busy || !library.runtime_directory}
                          onClick={() =>
                            void send({
                              operation: "UpdateApplicationLibraryDeployment",
                              deploymentId: selected,
                              entity: { runtime_directory: "" },
                            })
                          }
                        >
                          По умолчанию
                        </button>
                      </div>
                      {scenarios.length > 0 && (
                        <div className="application-library-scenarios">
                          {scenarios.map(
                            ({ id, setting, title, description }) => {
                              const key = String(setting);
                              return (
                                <div
                                  className="application-library-scenario"
                                  key={String(id)}
                                >
                                  <label>
                                    <input
                                      type="checkbox"
                                      checked={libraryParameters[key] === true}
                                      disabled={busy}
                                      onChange={(event) => {
                                        void send(
                                          override(
                                            key,
                                            event.currentTarget.checked,
                                            "parameters",
                                          ),
                                        );
                                      }}
                                    />
                                    {String(title)}
                                  </label>
                                  <p className="muted">{String(description)}</p>
                                </div>
                              );
                            },
                          )}
                        </div>
                      )}
                      <p className="muted">
                        Пакет: {String(library.libraryRef)} · ID задаётся при
                        создании
                      </p>
                    </section>
                    <ApplicationRegistryCredentials
                      key={`${selected}:${managed?.projectRevision}`}
                      libraryId={selected}
                      projectRevision={managed?.projectRevision}
                      value={library.registry_credentials}
                      registries={resolved?.registries ?? []}
                      disabled={busy}
                      runtimeDisabled={busy || draftActive || dirty}
                      onChange={(value) =>
                        void send({
                          operation: "UpdateApplicationLibraryDeployment",
                          deploymentId: selected,
                          entity: { registry_credentials: value },
                        })
                      }
                      save={saveSecrets ? saveApplicationSecrets : undefined}
                    />
                    <section className="application-library-placement">
                      <h3>Размещение</h3>
                      <p className="muted">
                        Серверы для экземпляров этой библиотеки
                      </p>
                      {availablePlacementHosts.length === 0 && (
                        <p>Нет серверов с выбранной средой контейнеризации.</p>
                      )}
                      {availablePlacementHosts.map((host) => (
                        <label className="application-placement" key={host}>
                          <input
                            type="checkbox"
                            checked={Object.hasOwn(
                              placements[host] ?? {},
                              selected,
                            )}
                            disabled={busy}
                            onChange={() =>
                              void send({
                                operation: Object.hasOwn(
                                  placements[host] ?? {},
                                  selected,
                                )
                                  ? "RemoveApplicationLibraryPlacement"
                                  : "SetApplicationLibraryPlacement",
                                deploymentId: selected,
                                hostId: host,
                                ...(Object.hasOwn(
                                  placements[host] ?? {},
                                  selected,
                                )
                                  ? {}
                                  : { placement: {} }),
                              })
                            }
                          />
                          <span>{host}</span>
                        </label>
                      ))}
                    </section>
                  </>
                )}
                {!slot && selectedTab === "Общие параметры" && (
                  <>
                    <p className="muted">
                      Общие значения библиотеки. Изменения сохраняются в
                      group_vars; собственные значения приложений задаются в их
                      настройках.
                    </p>
                    {["environment", "parameters"].map((section) => (
                      <ApplicationValueFields
                        key={selected + section + formEpoch}
                        compact
                        hiddenKeys={
                          section === "parameters"
                            ? [
                                "IDENTITY_GROUPS",
                                ...scenarios.map((scenario) =>
                                  String(scenario.setting),
                                ),
                              ]
                            : []
                        }
                        addControl={
                          section === "environment"
                            ? {
                                adding: addingEnvironment,
                                setAdding: setAddingEnvironment,
                              }
                            : undefined
                        }
                        label={
                          section === "environment"
                            ? "Общие ENV"
                            : "Общие параметры конфигурации"
                        }
                        value={objectValue(
                          objectValue(library.overrides)[section],
                        )}
                        defaults={objectValue(
                          objectValue(definition.defaults)[section],
                        )}
                        disabled={busy}
                        onDirtyChange={(value) =>
                          markChildDirty(value, section)
                        }
                        onSave={(value) =>
                          send(
                            Object.keys(value).length
                              ? override(section, value)
                              : remove(section),
                          )
                        }
                      />
                    ))}
                  </>
                )}
                {!slot && selectedTab === "Подключения" && (
                  <div className="application-library-connections">
                    <ApplicationBindings
                      key={selected + "bindings"}
                      value={objectValue(library.bindings)}
                      {...bindingChoices(definition, providedConnectionChoices)}
                      bindingsEdited={intents.some((intent) =>
                        intent.deploymentId === selected &&
                        (intent.entity?.bindings !== undefined ||
                          intent.operation === "ClearApplicationLibraryEndpointGroup")
                      )}
                      endpointGroupRef={libraryEndpointGroups[selected]}
                      onSaveEndpointGroup={(ref) =>
                        send({
                          operation: ref
                            ? "SetApplicationLibraryEndpointGroup"
                            : "ClearApplicationLibraryEndpointGroup",
                          deploymentId: selected,
                          ...(ref ? { value: ref } : {}),
                        })
                      }
                      disabled={busy}
                      onDirtyChange={(v) => markChildDirty(v, "bindings")}
                      onSave={(bindings) =>
                        send({
                          operation: "UpdateApplicationLibraryDeployment",
                          deploymentId: selected,
                          entity: { bindings },
                        })
                      }
                    />
                    <ApplicationProvidedConnections
                      secretSession={librarySecretSession}
                      definitions={objectValue(definition.provided_connections)}
                      value={objectValue(library.provided_connections)}
                      resolved={
                        freshSecrets
                          ? objectValue(resolved?.providedConnections)
                          : {}
                      }
                      disabled={busy}
                      onDirtyChange={(v, k) =>
                        markChildDirty(v, "provided:" + k)
                      }
                      onSave={(provided_connections) =>
                        send({
                          operation: "UpdateApplicationLibraryDeployment",
                          deploymentId: selected,
                          entity: { provided_connections },
                        })
                      }
                    />
                  </div>
                )}
                {!slot && selectedTab === "Ресурсы и секреты" && (
                  <>
                    <ApplicationLibraryResources
                      showAddActions={false}
                      deployments={managed?.deployments ?? {}}
                      key={selected + "resources"}
                      resources={objectValue(library.resources)}
                      resolvedTopics={resolvedTopics}
                      resolvedResources={resolvedResources}
                      redisDefaults={resourceDefaults("redis", "keys")}
                      databaseDefaults={resourceDefaults(
                        "postgresql",
                        "databases",
                      )}
                      clickhouseDefaults={resourceDefaults(
                        "clickhouse",
                        "databases",
                      )}
                      topicDefaults={resourceDefaults("kafka", "topics")}
                      bindings={objectValue(library.bindings)}
                      disabled={busy}
                      onDirtyChange={(v) => markChildDirty(v, "resources")}
                      onSave={(resources) =>
                        send({
                          operation: "UpdateApplicationLibraryDeployment",
                          deploymentId: selected,
                          entity: { resources },
                        })
                      }
                    />
                  </>
                )}
                {slot && selectedTab === "Основное" && (
                  <div className="application-instance-general">
                    <section className="application-section">
                      <div className="application-instance-name">
                        <span>Имя экземпляра · Core</span>
                        <strong>
                          {Object.entries(resolved?.instances ?? {}).find(
                            ([, instance]) => instance.slotId === slot,
                          )?.[0] ?? "Ещё не рассчитано"}
                        </strong>
                        <small>
                          Только чтение · по последней проверке проекта
                        </small>
                      </div>
                      {scalar(
                        "image",
                        "Образ контейнера",
                        defaults.image,
                        overrides.image,
                        (v) => send(override("image", v)),
                        () => send(remove("image")),
                      )}
                    </section>
                    <section
                      className="application-section application-general-summary"
                      aria-label="Сводка конфигурации"
                    >
                      <h3>Библиотека и подключения</h3>
                      <dl className="application-overview-lines">
                        <dt>Размещение</dt>
                        <dd>
                          {Object.keys(placements)
                            .filter((host) =>
                              Object.hasOwn(placements[host] ?? {}, selected),
                            )
                            .join(", ") || "Не задано"}
                        </dd>
                        <dt>Подключения</dt>
                        <dd>
                          {Object.entries(appConnections).map(([name, raw]) => {
                            const binding = String(
                              objectValue(raw).library_binding ?? "",
                            );
                            const target = objectValue(
                              objectValue(library.bindings)[binding],
                            );
                            return (
                              <span
                                key={name}
                                title={`${binding}: ${String(target.deploymentRef ?? target.profileRef ?? (target.providedConnectionRef ? JSON.stringify(target.providedConnectionRef) : "Не задано"))}`}
                              >
                                {name}
                              </span>
                            );
                          })}
                        </dd>
                      </dl>
                      <button
                        className="application-link"
                        onClick={() =>
                          navigate(() => {
                            setSlot("");
                            setTab("Подключения");
                          })
                        }
                      >
                        Настроить подключения библиотеки ↗
                      </button>
                    </section>
                    <ApplicationReadiness
                      key={
                        selected + slot + JSON.stringify(overrides.readiness)
                      }
                      value={objectValue(overrides.readiness)}
                      defaults={objectValue(defaults.readiness)}
                      disabled={busy}
                      onDirtyChange={(v) => markChildDirty(v, "readiness")}
                      onSave={(value) => send(override("readiness", value))}
                      onReset={() => send(remove("readiness"))}
                    />
                    <div className="application-general-ports">
                      <ApplicationPorts
                        compact
                        key={selected + slot + "port-sources"}
                        sources={portSources}
                        value={objectValue(overrides.ports)}
                        disabled={busy}
                        onDirtyChange={(v) => markChildDirty(v, "add-port")}
                        onSave={(name, value) =>
                          send(override(name, value, "ports"))
                        }
                      />
                      <section className="application-section application-general-port-overrides">
                        {" "}
                        <h3>Host → Container</h3>
                        {Object.entries({
                          ...objectValue(defaults.ports),
                          ...objectValue(overrides.ports),
                        }).map(([listener, raw]) => {
                          const d = objectValue(
                            objectValue(defaults.ports)[listener],
                          );
                          const a = objectValue(
                            objectValue(overrides.ports)[listener],
                          );
                          return (
                            <fieldset key={listener}>
                              <legend>{listener}</legend>
                              {(
                                [
                                  ["published", "Порт хоста"],
                                  ["container", "Порт контейнера"],
                                ] as const
                              ).map(([side, label]) =>
                                scalar(
                                  `port:${listener}:${side}`,
                                  label,
                                  d[side],
                                  a[side],
                                  (v) =>
                                    send(
                                      override(
                                        listener,
                                        { ...a, [side]: Number(v) },
                                        "ports",
                                      ),
                                    ),
                                  () => {
                                    const remaining = { ...a };
                                    delete remaining[side];
                                    return send(
                                      Object.keys(remaining).length
                                        ? override(listener, remaining, "ports")
                                        : remove(listener, "ports"),
                                    );
                                  },
                                  "number",
                                ),
                              )}
                              {raw === null && <p>Недоступная схема порта</p>}
                            </fieldset>
                          );
                        })}
                      </section>
                      <details className="application-general-endpoint">
                        <summary>Endpoint · публикация HAProxy / DNS</summary>
                        <p>
                          Публикацию и совместимость backend/TLS проверяет Core.
                        </p>
                        {freshBaseline && Object.entries(objectValue(
                          objectValue(resolvedInstance).publicEndpoints,
                        )).map(([route, address]) => (
                          <p key={route}>{route.toUpperCase()} · {String(address)}</p>
                        ))}
                        <fieldset>
                          <legend>Общие настройки endpoint</legend>
                          <ApplicationValueFields
                          key={selected + slot + "endpoint"}
                          label="endpoint"
                          controls={{...endpointControls, publish_after_ready: {choices:["false","true"]}}}
                          compact
                          value={objectValue(overrides.endpoint)}
                          defaults={{ publish_after_ready: false, ...objectValue(defaults.endpoint) }}
                          stringKeys={["listener", "backend_directive"]}
                          disabled={busy}
                          onDirtyChange={(v) => markChildDirty(v, "endpoint")}
                          onSave={(value) =>
                            send(
                              Object.keys(value).length
                                ? override("endpoint", value)
                                : remove("endpoint"),
                            )
                          }
                          />
                        </fieldset>
                        {(["https", "tcp"] as const).map((route) => {
                          const authoredRoute = objectValue(objectValue(overrides.endpoints)[route]);
                          const inheritedRoute = objectValue(objectValue(defaults.endpoints)[route]);
                          const existingRoute = route === "https" && !Object.keys(inheritedRoute).length
                            ? { ...objectValue(defaults.endpoint), ...objectValue(overrides.endpoint) }
                            : inheritedRoute;
                          const routeDefaults = route === "https"
                            ? { enabled: false, listener: "", protocol: "http", backend_directive: "", ...existingRoute }
                            : { enabled: false, listener: "", public_port: "", ...existingRoute };
                          delete (routeDefaults as ObjectValue).endpoint_group;
                          delete (routeDefaults as ObjectValue).publish_after_ready;
                          const missingField = (currentRoute: ObjectValue) => !listeners.includes(String(currentRoute.listener))
                            ? "Сначала укажите listener из портов приложения."
                            : route === "tcp" && (!Number.isInteger(currentRoute.public_port) ||
                              Number(currentRoute.public_port) < tcpFields.public_port.minimum ||
                              Number(currentRoute.public_port) > tcpFields.public_port.maximum)
                              ? "Сначала укажите public_port." : undefined;
                          const label = `Маршрут ${route.toUpperCase()}`;
                          return (
                            <fieldset key={selected + slot + route}>
                              <legend>{label}</legend>
                              <ApplicationValueFields
                                label={label}
                                compact
                                value={authoredRoute}
                                controls={{
                                  ...endpointControls,
                                  enabled: {choices:["false","true"], blockedTrue: missingField({...routeDefaults,...authoredRoute})},
                                  public_port: tcpFields.public_port,
                                }}
                                defaults={routeDefaults}
                                stringKeys={["listener", "backend_directive"]}
                                disabled={busy}
                                onDirtyChange={(dirty) => markChildDirty(dirty, route)}
                                onSave={async (value) => {
                                  if (!Object.keys(value).length) return send(remove(route, "endpoints"));
                                  const setting: ObjectValue = { ...existingRoute, enabled: routeDefaults.enabled, ...value };
                                  delete setting.endpoint_group;
                                  delete setting.publish_after_ready;
                                  const missing = setting.enabled === true && missingField(setting);
                                  if (missing) {
                                    setError(missing);
                                    return false;
                                  }
                                  return send(override(route, setting, "endpoints"));
                                }}
                              />
                            </fieldset>
                          );
                        })}
                      </details>
                    </div>
                  </div>
                )}

                {slot && selectedTab === "Запуск" && (
                  <>
                    <ApplicationTopicBindings
                      resolvedTopics={resolvedTopics}
                      connections={appConnections}
                      resources={objectValue(library.resources)}
                      bindings={objectValue(library.bindings)}
                      deployments={managed?.deployments ?? {}}
                      defaults={objectValue(defaults.topicBindings)}
                      authored={objectValue(overrides.topicBindings)}
                      disabled={busy}
                      onSave={(value) => send(override("topicBindings", value))}
                      onReset={() => send(remove("topicBindings"))}
                    />
                    {hosts.length > 1 && (
                      <label>
                        Наследуемые значения для сервера
                        <select
                          value={selectedBaselineHost}
                          onChange={(e) =>
                            navigate(() => setBaselineHost(e.target.value))
                          }
                        >
                          {hosts.map((host) => (
                            <option key={host}>{host}</option>
                          ))}
                        </select>
                      </label>
                    )}
                    {commonActive && !freshBaseline && (
                      <p className="muted">
                        Унаследованные значения требуют проверки сохранённого
                        проекта в Core. ENV показывают исходные defaults пакета
                        и явные переопределения без вычисления Ansible;
                        настройки конфигурации — только явные переопределения.
                      </p>
                    )}
                    <section className="application-section application-startup-policy">
                      <h3>Команда и политика запуска</h3>
                      <div className="application-startup-policy-fields">
                        {scalar(
                          "command",
                          "Команда · каждый аргумент с новой строки",
                          Array.isArray(defaults.command)
                            ? defaults.command.join("\n")
                            : undefined,
                          Array.isArray(overrides.command)
                            ? overrides.command.join("\n")
                            : undefined,
                          (v) => send(override("command", v.split("\n"))),
                          () => send(remove("command")),
                          "multiline",
                        )}
                        {(["user", "restart"] as const).map((field) =>
                          scalar(
                            field,
                            field,
                            defaults[field],
                            overrides[field],
                            (v) => send(override(field, v)),
                            () => send(remove(field)),
                          ),
                        )}
                      </div>
                    </section>
                    <section className="application-section">
                      <ApplicationValueFields
                        key={selected + slot + "environment"}
                        label="Переменные окружения (ENV)"
                        compact
                        addControl={{
                          adding: addingEnvironment,
                          setAdding: setAddingEnvironment,
                        }}
                        value={objectValue(overrides.environment)}
                        defaults={objectValue(
                          freshBaseline
                            ? inherited.environment
                            : defaults.environment,
                        )}
                        resolvedValues={
                          freshBaseline && !dirty && !busy
                            ? objectValue(
                                objectValue(
                                  instancePlacements[selectedBaselineHost],
                                ).environment,
                              )
                            : {}
                        }
                        defaultLabel={
                          freshBaseline
                            ? "Унаследовано · последний расчёт Core"
                            : undefined
                        }
                        disabled={busy}
                        onDirtyChange={(v) => markChildDirty(v, "environment")}
                        onSave={(value) =>
                          send(
                            Object.keys(value).length
                              ? override("environment", value)
                              : remove("environment"),
                          )
                        }
                      />
                      <p className="muted">
                        ENV передаются процессу контейнера.
                      </p>
                    </section>
                    {(Object.keys(objectValue(startupDefaults.parameters))
                      .length > 0 ||
                      commonActive ||
                      Object.keys(objectValue(overrides.parameters)).length >
                        0) && (
                      <section className="application-section">
                        <ApplicationValueFields
                          key={selected + slot + "parameters"}
                          label="Настройки конфигурации"
                          value={objectValue(overrides.parameters)}
                          defaults={objectValue(startupDefaults.parameters)}
                          defaultLabel={
                            freshBaseline
                              ? "Унаследовано · последний расчёт Core"
                              : undefined
                          }
                          disabled={busy}
                          onDirtyChange={(v) => markChildDirty(v, "parameters")}
                          onSave={(value) =>
                            send(
                              Object.keys(value).length
                                ? override("parameters", value)
                                : remove("parameters"),
                            )
                          }
                        />
                        <p className="muted">
                          Значения для шаблонов конфигурации пакета; не ENV.
                        </p>
                      </section>
                    )}
                  </>
                )}

                {slot && selectedTab === "Секреты" && (
                  <>
                    <h3>Секреты подключений</h3>
                    <p>
                      Подключения настраиваются в библиотеке. Здесь — источники
                      секретов, переменные приложения и права. Пароли — только в
                      сессии.
                    </p>
                    <ApplicationCredentials
                      secretSession={librarySecretSession}
                      resolvedAccounts={resolvedSecretAccounts}
                      sharedSecretRefs={Object.keys(secretRefCounts).filter(
                        (ref) => secretRefCounts[ref] > 1,
                      )}
                      renderVariables={(account, field) => (
                        <ApplicationSecretBindings
                          credential={{ account, field }}
                          value={objectValue(overrides.provisioner)}
                          defaults={objectValue(defaults.provisioner)}
                          accounts={[]}
                          disabled={busy}
                          onDirtyChange={(v) =>
                            markChildDirty(
                              v,
                              `secret_bindings:${account}:${field}`,
                            )
                          }
                          onSave={(value) =>
                            send(
                              Object.keys(value).length
                                ? override("provisioner", value)
                                : remove("provisioner"),
                            )
                          }
                        />
                      )}
                      variableBindings={{
                        ...objectValue(
                          objectValue(defaults.provisioner).secret_bindings,
                        ),
                        ...objectValue(
                          objectValue(overrides.provisioner).secret_bindings,
                        ),
                      }}
                      resources={objectValue(library.resources)}
                      resolvedResources={resolvedResources}
                      deploymentTypes={Object.fromEntries(
                        Object.entries(managed?.deployments ?? {}).map(
                          ([id, row]) => [id, row.serviceType],
                        ),
                      )}
                      bindings={objectValue(library.bindings)}
                      onDirtyChange={markChildDirty}
                      defaults={defaults}
                      authored={authored}
                      connections={appConnections}
                      disabled={busy}
                      onSave={(accounts) =>
                        send({
                          operation: "SetApplicationLibrarySlot",
                          deploymentId: selected,
                          entityId: slot,
                          entity: { accounts },
                        })
                      }
                    />
                    {draftActive && (
                      <p>
                        Для сессионного ввода сначала сохраните изменения
                        проекта.
                      </p>
                    )}
                  </>
                )}
                {slot && selectedTab === "Файлы" && (
                  <>
                    <ApplicationFileSettings
                      key={
                        selected + slot + JSON.stringify(overrides.config_files)
                      }
                      authored={overrides.config_files}
                      defaults={defaults.config_files}
                      disabled={busy}
                      onDirtyChange={(v) => markChildDirty(v, "files")}
                      onSave={(value) => send(override("config_files", value))}
                      onReset={() => send(remove("config_files"))}
                    />
                    <p>
                      AppRole identity и runtime paths разрешает Core. Значения
                      секретов не сохраняются в файлы проекта.
                    </p>
                  </>
                )}

                {slot && selectedTab === "Состояние" && (
                  <>
                    <p>
                      Расчёт для сохранённой ревизии:{" "}
                      {snapshot?.projectRevision ?? "Не рассчитано"}.{" "}
                      {intents.length > 0 && "Есть изменения проекта."}
                    </p>
                    <p>
                      Origin: ANSIBLE / RESOLUTION_SCOPE; точный источник
                      каждого поля не определяется.
                    </p>
                    <details className="application-state-diagnostics">
                      <summary>
                        Рассчитанная конфигурация · диагностика Core
                      </summary>
                      <pre>
                        {JSON.stringify(
                          Object.fromEntries(
                            Object.entries(resolved?.instances ?? {}).filter(
                              ([, instance]) => instance.slotId === slot,
                            ),
                          ),
                          null,
                          2,
                        )}
                      </pre>
                    </details>
                    <p>
                      Работа контейнера, подключения и endpoint Verify: нет
                      текущих данных наблюдения. Результаты запусков доступны на
                      странице установки.
                    </p>
                  </>
                )}
              </div>
            </>
          )}
          <footer>
            <div className="application-draft-status">
              <strong>
                {intents.length
                  ? `В черновике: ${intents.length}`
                  : "Нет изменений"}
              </strong>
              <small>Сохранение не запускает установку</small>
            </div>
            <button
              className="outline"
              disabled={busy || intents.length === 0 || dirty}
              onClick={onReview}
            >
              Показать изменения проекта
            </button>
            {dirty && (
              <span role="status">
                Есть ввод, ещё не добавленный в черновик
              </span>
            )}
          </footer>
        </article>
      </div>
    </section>
  );
}
