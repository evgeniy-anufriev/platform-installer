import { useCallback, useEffect, useRef, useState } from "react";
import type {
  EditResult,
  ExecutionNodeContext,
  ExecutionNodePreparation,
  PreparationProgress,
  ExecutionNodeReadiness,
  HostKeyProbeResult,
  ServerInformationResult,
  EndpointPreview,
  InstallationState,
  InstallationPlanOperation,
  InstallationPlanRequest,
  InstallationExecutionMode,
  InstallationRunOperation,
  InstallationEventView,
  OpenResult,
  ProjectExportOperationResult,
  ProjectBackend,
  RuntimeBundleUpdate,
  OrphanRunRecovery,
  SessionCredentialInput,
  SessionCredentialStatus,
  VerifiedPKIView,
  VerificationStatus,
  SecretOutputPackagesOperation,
  SecretOutputDeliveryOperation,
  ServiceConfigurationPreview,
} from "./backend";
import {
  backend,
  secretOutputDeliveryUnavailable,
  secretOutputListingUnavailable,
} from "./backend";
import { type ServerIntent, ServersPage } from "./ServersPage";
import {
  type CertificateIntent,
  type CertificateSourceOptions,
  CertificatesPage,
} from "./CertificatesPage";
import {
  type DeploymentIntent,
  type EndpointIntent,
  type PlacementIntent,
  type ProviderIntent,
  TopologyPage,
} from "./TopologyPage";
import { type ConfigurationIntent, ServicesPage } from "./ServicesPage";
import { InstallationPage } from "./InstallationPage";
import { UtilityPages } from "./UtilityPages";
import {
  beginRunProgress,
  installationDisplay,
  observeRunEvent,
  type RunProgress,
} from "./installationPresentation";
import { executionNodeCombinedStatus, type ExecutionNodeCombinedStatus } from "./executionNodeLabels";
import "./edit.css";
import {
  ApplicationsPage,
  isApplicationIntent,
  type ApplicationIntent,
} from "./ApplicationsPage";

type Page =
  | "project"
  | "servers"
  | "topology"
  | "certificates"
  | "applications"
  | "services"
  | "installation"
  | "logs"
  | "help"
  | "about"
  | "settings";
type StructuralIntent =
  | {
      operation: "SetProjectSetting";
      setting: "platform_data_root_directory" | "platform_name_prefix";
      value: string;
    }
  | ServerIntent
  | DeploymentIntent
  | PlacementIntent
  | EndpointIntent
  | ProviderIntent
  | CertificateIntent
  | ConfigurationIntent
  | ApplicationIntent;
type ProjectSettingDraftValues = Partial<
  Record<"platform_data_root_directory" | "platform_name_prefix", string>
>;

function projectSettingValuesFromDraft(
  intents: StructuralIntent[],
): ProjectSettingDraftValues {
  const values: ProjectSettingDraftValues = {};
  for (const intent of intents) {
    if (intent.operation === "SetProjectSetting")
      values[intent.setting] = intent.value;
  }
  return values;
}

type ServicePreviewObservation = {
  value: ServiceConfigurationPreview;
  displayServices: ServiceConfigurationPreview["services"];
  deploymentTypes: Record<string, string>;
  projectId?: string;
  root: string;
  selectionKind: string;
  selectedHostId?: string;
  safeLabel?: string;
};
type PreviewValues = ServiceConfigurationPreview["services"][string]["configuration"];
const retainResolvedPreviewValues = (previous: PreviewValues = {}, next: PreviewValues = {}): PreviewValues => ({
  ...previous,
  ...Object.fromEntries(Object.entries(next).filter(([key, item]) =>
    item.state === "RESOLVED" && item.value !== undefined || previous[key]?.state !== "RESOLVED" || previous[key]?.value === undefined)),
});
const navigation: Array<{ id: Page | string; label: string; icon: string }> = [
  { id: "project", icon: "M2 6h8l2 3h10v11H2z", label: "Проект" },
  {
    id: "servers",
    icon: "M3 3h18v7H3z M3 14h18v7H3z M6 6.5h2 M6 17.5h2",
    label: "Серверы",
  },
  {
    id: "topology",
    icon: "M9 2h6v5H9z M3 16h6v5H3z M15 16h6v5h-6z M12 7v5 M6 16v-4h12v4",
    label: "Топология",
  },
  {
    id: "certificates",
    icon: "M12 2l8 3v6c0 5-4 9-8 11-4-2-8-6-8-11V5z M8 11l3 3 5-6",
    label: "Сертификаты",
  },
  {
    id: "services",
    icon: "M3 6h6m4 0h8 M3 12h12m4 0h2 M3 18h2m4 0h12 M9 3v6m6 0v6M5 15v6",
    label: "Сервисы",
  },
  {
    id: "applications",
    icon: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    label: "Приложения",
  },
  {
    id: "installation",
    icon: "M12 2v12m-5-5 5 5 5-5 M3 15v6h18v-6",
    label: "Установка",
  },
  {
    id: "logs",
    icon: "M5 2h14v20H5z M8 7h8 M8 12h8 M8 17h5",
    label: "Журналы",
  },
  {
    id: "help",
    icon: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z M9 9a3 3 0 1 1 5 2.3c-1.3.9-2 1.3-2 3 M12 17v.2",
    label: "Справка",
  },
  {
    id: "about",
    icon: "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20z M12 11v6 M12 7v.2",
    label: "О программе",
  },
  {
    id: "settings",
    icon: "M10 3h4l1 3 3 1 2 1-1 3 1 3-2 2-3 1-1 3h-4l-1-3-3-1-2-2 1-3-1-3 2-1 3-1z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
    label: "Настройки",
  },
];
const count = (value: unknown) =>
  value && typeof value === "object" ? Object.keys(value).length : 0;
const exportExclusionLabels: Record<string, string> = {
  DRAFT: "черновики",
  RUNTIME_CREDENTIALS: "учётные данные сеанса",
  GENERATED_STATE: "созданное системой состояние",
  RUNTIME_STATE: "состояние выполнения",
  PLANS: "планы",
  FACTS: "обнаруженные сведения",
  LOGS: "журналы",
  RESULTS: "результаты",
  VERIFICATION_EVIDENCE: "данные проверки",
};
const exportExclusionLabel = (category: string) =>
  exportExclusionLabels[category] ?? "другие служебные данные";
const verificationLabel = (status: string, failed = false, warnings = false) => {
  if (status === "UNVERIFIED" && failed) return "Проверка недоступна";
  switch (status) {
    case "VERIFIED":
      return warnings ? "Проверено с предупреждениями" : "Проверено";
    case "INVALID":
      return "Ошибки проверки";
    case "VERIFYING":
      return "Проверяется";
    case "STALE":
      return "Проверка устарела";
    case "UNAVAILABLE":
      return "Проверка недоступна";
    default:
      return "Не проверено";
  }
};

const verificationErrorMessage = (code: string): string => {
  if (code === "PROJECT_TRANSFER_FAILED")
    return "Не удалось передать проект на узел выполнения для проверки. Проверьте доступ SSH и права на временный каталог, затем повторите проверку. Сохранённый проект не изменён.";
  if (code === "BINDING_REQUIRED")
    return "Для проверки настройте узел выполнения на странице «Серверы». Сохранённый проект не изменён.";
  if (code === "EXECUTION_NODE_READY_REQUIRED")
    return "Для проверки нужен готовый узел выполнения. Откройте «Серверы» и проверьте его состояние.";
  if (code === "EXECUTION_RUNTIME_IDENTITY_UNCONFIRMED")
    return "Нет подтверждённой привязки к runtime узла выполнения. На странице «Серверы» задайте учётные данные сеанса, проверьте SSH-ключ и подготовьте узел, затем повторите проверку проекта.";
  const safeCode = /^[A-Z][A-Z0-9_]{0,95}$/u.test(code)
    ? code
    : "PROJECT_VERIFY_FAILED";
  return `Проверка недоступна (код: ${safeCode}). Сохранённый проект не изменён.`;
};

function projectFolderNameError(value: string): string | null {
  const leaf = value.trim();
  if (!leaf) return null; // The existing required-field message handles this.
  if (
    value !== leaf ||
    new TextEncoder().encode(leaf).length > 256 ||
    /[<>:"/\\|?*\u0000-\u001f]/u.test(leaf) ||
    leaf === "." ||
    leaf === ".." ||
    leaf.endsWith(".") ||
    /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$/iu.test(leaf)
  ) {
    return "Название должно быть допустимым именем одной папки Windows (не более 256 байт).";
  }
  return null;
}

function certificateSourceOptions(
  managed: OpenResult["managed"],
  intents: StructuralIntent[],
): CertificateSourceOptions {
  const hosts = new Set(Object.keys(managed?.servers || {}));
  const deployments = new Set(Object.keys(managed?.deployments || {}));
  const members = new Map<string, { deploymentId: string; memberId: string }>();
  for (const placement of managed?.memberPlacements || [])
    members.set(`${placement.deploymentId}\u0000${placement.memberId}`, {
      deploymentId: placement.deploymentId,
      memberId: placement.memberId,
    });
  for (const intent of intents) {
    if (intent.operation === "CreateServer") hosts.add(intent.hostId);
    if (intent.operation === "DeleteServer") hosts.delete(intent.hostId);
    if (intent.operation === "CreateServiceDeployment")
      deployments.add(intent.deploymentId);
    if (intent.operation === "DeleteServiceDeployment") {
      deployments.delete(intent.deploymentId);
      for (const [key, member] of members)
        if (member.deploymentId === intent.deploymentId) members.delete(key);
    }
    if (intent.operation === "ReconcileDeploymentPlacement") {
      for (const [key, member] of members)
        if (member.deploymentId === intent.deploymentId) members.delete(key);
      for (const member of intent.members)
        members.set(`${intent.deploymentId}\u0000${member.memberId}`, {
          deploymentId: intent.deploymentId,
          memberId: member.memberId,
        });
    }
  }
  return {
    hosts: [...hosts].sort(),
    deployments: [...deployments].sort(),
    members: [...members.values()]
      .filter((member) => deployments.has(member.deploymentId))
      .sort((left, right) =>
        `${left.deploymentId}\u0000${left.memberId}`.localeCompare(
          `${right.deploymentId}\u0000${right.memberId}`,
        ),
      ),
  };
}

export function App({ api = backend }: { api?: ProjectBackend }) {
  const [result, setResult] = useState<OpenResult>({
    status: "NO_PROJECT",
  } as OpenResult);
  const [bundleUpdate, setBundleUpdate] = useState<RuntimeBundleUpdate | null>(
    null,
  );
  const [orphanRun, setOrphanRun] = useState<OrphanRunRecovery | null>(null);
  const [serverInformation, setServerInformation] = useState<
    Record<string, ServerInformationResult>
  >({});
  const [bundleBusy, setBundleBusy] = useState(false);
  const [page, setPage] = useState<Page>("project");
  const [loading, setLoading] = useState(false);
  const [hostExitStatus, setHostExitStatus] = useState("");
  const [creating, setCreating] = useState(false);
  const [projectDialog, setProjectDialog] = useState(false);
  const [exportDialog, setExportDialog] = useState(false);
  const [exportParent, setExportParent] = useState("");
  const [exportName, setExportName] = useState("");
  const [exportOperation, setExportOperation] =
    useState<ProjectExportOperationResult | null>(null);
  const [exportBusy, setExportBusy] = useState(false);
  const [name, setName] = useState("");
  const [root, setRoot] = useState("");
  const [parent, setParent] = useState("");
  const [separator, setSeparator] = useState("\\");
  const [nameRequired, setNameRequired] = useState(false);
  const [createError, setCreateError] = useState<OpenResult["error"] | null>(
    null,
  );
  const [edit, setEdit] = useState<EditResult | null>(null);
  const [editError, setEditError] = useState<EditResult["error"] | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  const [sessionId, setSessionId] = useState("");
  const [commandCount, setCommandCount] = useState(0);
  const [intents, setIntents] = useState<StructuralIntent[]>([]);
  const [serviceFormEpoch, setServiceFormEpoch] = useState(0);
  const [topologyTab, setTopologyTab] = useState<
    "services" | "servers" | "entryPoints"
  >("services");
  const [selectedTopologyDeployment, setSelectedTopologyDeployment] =
    useState("");
  const [selectedTopologyHost, setSelectedTopologyHost] = useState("");
  const [servicesView, setServicesView] = useState<"list" | "detail">("list");
  const [selectedServiceDeployment, setSelectedServiceDeployment] =
    useState("");
  const [selectedServiceMember, setSelectedServiceMember] = useState("");
  const [focusServiceMemberSettings, setFocusServiceMemberSettings] =
    useState(false);
  const [certificateReturn, setCertificateReturn] = useState<{
    deploymentId: string;
    memberId?: string;
  } | null>(null);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [refreshRequired, setRefreshRequired] = useState(false);
  const [refreshRoot, setRefreshRoot] = useState("");
  const [refreshError, setRefreshError] = useState("");
  const [serverTypes, setServerTypes] = useState<
    Array<{ id: string; displayName: string }>
  >([]);
  const [serviceExecutionPriorities, setServiceExecutionPriorities] = useState<
    Array<{ serviceType: string; priority: number | null }>
  >([]);
  const [libraryExecutionPriorities, setLibraryExecutionPriorities] = useState<
    Array<{ libraryName: string; priority: number | null }>
  >([]);
  const [applicationConfigVersion, setApplicationConfigVersion] = useState<
    number | undefined
  >();
  const [configError, setConfigError] = useState<string | null>(null);
  const [credentialStatus, setCredentialStatus] =
    useState<SessionCredentialStatus | null>(null);
  const [executionNode, setExecutionNode] =
    useState<ExecutionNodeContext | null>(null);
  const [serviceConfigurationPreview, setServiceConfigurationPreview] =
    useState<ServicePreviewObservation | undefined>(undefined);
  const [servicePreviewAttempt, setServicePreviewAttempt] = useState(0);
  const [coreAdmittedProject, setCoreAdmittedProject] = useState("");
  const [
    serviceConfigurationPreviewError,
    setServiceConfigurationPreviewError,
  ] = useState("");
  const servicePreviewRequests = useRef(
    new Map<string, Promise<ServiceConfigurationPreview>>(),
  );
  const [installationState, setInstallationState] = useState<
    InstallationState | undefined
  >(undefined);
  const [installationTab, setInstallationTab] = useState<
    "summary" | "plan" | "execution" | "result"
  >("summary");
  const [installationExecutionMode, setInstallationExecutionMode] =
    useState<InstallationExecutionMode>("FULL_PROJECT");
  useEffect(() => setInstallationExecutionMode("FULL_PROJECT"), [result.root]);
  const [installationVaultSources, setInstallationVaultSources] = useState<
    InstallationPlanRequest["applicationVaultSources"]
  >({});
  useEffect(() => setInstallationVaultSources({}), [result.root]);
  const [installationPlan, setInstallationPlan] = useState<
    InstallationPlanOperation | undefined
  >(undefined);
  const [approvalErrorAttempt, setApprovalErrorAttempt] = useState(0);
  const [installationBusy, setInstallationBusy] = useState(false);
  const [installationStarting, setInstallationStarting] = useState(false);
  const [installationRun, setInstallationRun] = useState<
    InstallationRunOperation | undefined
  >(undefined);
  const [installationEvents, setInstallationEvents] = useState<
    InstallationEventView[]
  >([]);
  const [runProgress, setRunProgress] = useState<RunProgress | undefined>();
  const runProgressRef = useRef<RunProgress | undefined>(undefined);
  const [runPlan, setRunPlan] = useState<InstallationPlanOperation["plan"]>();
  const activeRunIdRef = useRef("");
  const lastAutoDeliveryRunId = useRef("");
  const earlyOutputDeliveries = useRef({
    runId: "",
    deployments: new Set<string>(),
  });
  const outputDeliveryQueue = useRef(Promise.resolve());
  const [installationSubscription, setInstallationSubscription] = useState("");
  const installationSubscriptionRef = useRef("");
  const resyncingRunIdRef = useRef("");
  const lastRecoveryCursorRef = useRef(new Map<string, number>());
  const [secretOutputPackages, setSecretOutputPackages] = useState<
    SecretOutputPackagesOperation | undefined
  >();
  const [outputDelivery, setOutputDelivery] = useState<
    SecretOutputDeliveryOperation | undefined
  >();
  const [endpointPreview, setEndpointPreview] = useState<
    EndpointPreview | undefined
  >(undefined);
  const [verifiedPKI, setVerifiedPKI] = useState<VerifiedPKIView | undefined>(
    undefined,
  );
  const endpointPreviewRequest = useRef(0);
  const destination = parent ? `${parent}${separator}${name.trim()}` : root;
  const nameError = projectFolderNameError(name);
  const [applicationFormDirty, setApplicationFormDirty] = useState(false);
  const confirmApplicationExit = () => {
    if (
      applicationFormDirty &&
      !window.confirm("Отбросить незавершённый ввод формы приложения?")
    )
      return false;
    setApplicationFormDirty(false);
    return true;
  };
  const requestPage = (next: Page) => {
    if (page === next) return;
    if (
      ["services", "applications", "installation"].includes(next) &&
      !corePagesAvailable
    )
      return;
    if (page === "applications" && !confirmApplicationExit()) return;
    setPage(next);
  };
  const snapshot = result.snapshot;
  const managed = result.managed;
  const verification = result.verification || { status: "UNVERIFIED" };
  const verificationWarnings = verification.status === "VERIFIED" &&
    verification.projectRevision === result.managed?.projectRevision &&
    !!verification.projectRevision &&
    !!verification.findings?.some((finding) => finding.severity === "WARNING");
  const local = result.project;
  const project = snapshot?.project as Record<string, unknown> | undefined;
  const empty =
    result.status === "OPEN" &&
    result.classification === "EMPTY_MANAGED_PROJECT" &&
    local &&
    !snapshot;
  const projectOpen = result.status === "OPEN";
  useEffect(() => {
    let active = true;
    setBundleUpdate(null);
    setOrphanRun(null);
    if (projectOpen && api.chooseRuntimeBundleUpdate) {
      void api
        .chooseRuntimeBundleUpdate()
        .then((next) => {
          if (active) setBundleUpdate(next);
        })
        .catch(() => {
          if (active)
            setBundleUpdate({ status: "BLOCKED" } as RuntimeBundleUpdate);
        });
    }
    return () => {
      active = false;
    };
  }, [api, projectOpen, result.root, result.managed?.projectRevision]);
  const topologyAvailable =
    projectOpen &&
    (result.classification === "EMPTY_MANAGED_PROJECT" ||
      result.classification === "MANAGED_PROJECT");
  const executionReady = executionNode?.status === "READY";
  const installationView = installationDisplay(
    installationState,
    installationRun,
    runProgress,
    installationStarting,
  );
  const title = empty
    ? local.name
    : project?.name
      ? String(project.name)
      : local?.name || "Проект не открыт";
  const certificateSources = certificateSourceOptions(managed, intents);
  const savedServiceConfigurationPreview =
    executionNode?.status === "READY" &&
    !!executionNode.runtimeDigest &&
    !!serviceConfigurationPreview &&
    serviceConfigurationPreview.root === result.root &&
    serviceConfigurationPreview.value.projectRevision ===
      managed?.projectRevision &&
    serviceConfigurationPreview.value.runtimeDigest ===
      executionNode.runtimeDigest &&
    serviceConfigurationPreview.selectionKind === executionNode.selectionKind &&
    serviceConfigurationPreview.selectedHostId ===
      executionNode.selectedHostId &&
    serviceConfigurationPreview.safeLabel === executionNode.safeLabel
      ? serviceConfigurationPreview.value
      : undefined;
  const projectDeployments = managed?.deployments ??
    (snapshot?.serviceDeployments as Record<string, { serviceType?: string }> | undefined);
  const showVaultStatus = projectOpen &&
    Object.values(projectDeployments ?? {}).some((deployment) => deployment?.serviceType === "vault");
  const vaultStatus = savedServiceConfigurationPreview?.vaultStatus;
  const coreProjectionReady = !!savedServiceConfigurationPreview;
  const coreProjectKey = projectOpen && result.root
    ? JSON.stringify([result.root, result.project?.id]) : "";
  // Navigation admission survives saved-revision/runtime refreshes. It is
  // neither current Core evidence nor permission to approve or start a plan.
  const corePagesAvailable = coreProjectionReady ||
    (!!coreProjectKey && coreAdmittedProject === coreProjectKey);
  useEffect(() => setCoreAdmittedProject(""), [coreProjectKey]);
  useEffect(() => {
    if (coreProjectionReady) setCoreAdmittedProject(coreProjectKey);
  }, [coreProjectionReady, coreProjectKey]);
  const projectVerificationIsNext =
    projectOpen &&
    !!managed &&
    !!api.verifyProject &&
    result.catalog?.status === "READY" &&
    executionReady &&
    !!executionNode?.runtimeDigest &&
    !sessionId &&
    !editBusy &&
    !refreshRequired &&
    !["STARTING", "RUNNING", "CANCELLING"].includes(
      installationRun?.run?.state || "",
    ) &&
    ["UNVERIFIED", "STALE"].includes(verification.status);
  const visibleServiceConfigurationPreview =
    serviceConfigurationPreview && serviceConfigurationPreview.root === result.root &&
    serviceConfigurationPreview.projectId === result.project?.id
      ? { ...serviceConfigurationPreview.value, services: Object.fromEntries(
          Object.entries(serviceConfigurationPreview.displayServices).filter(([id]) =>
            managed?.deployments[id]?.serviceType === serviceConfigurationPreview.deploymentTypes[id]),
        ) }
      : undefined;
  const serviceConfigurationPreviewNotice = serviceConfigurationPreviewError || (coreProjectionReady
    ? ""
    : commandCount !== 0
      ? "Сохраните или отмените изменения проекта, чтобы получить Core-проекцию."
      : !executionReady
        ? "Для получения Core-проекции выберите и подготовьте узел выполнения на странице «Серверы»."
        : !executionNode?.runtimeDigest
          ? "Core-проекция недоступна: runtime узла выполнения не подтверждён. Проверьте или подготовьте узел."
          : !managed?.projectRevision
            ? "Core-проекция недоступна: ревизия проекта не определена. Сохраните проект."
            : serviceConfigurationPreviewError ||
              "Получение Core-проекции для сохранённой ревизии.");

  useEffect(() => {
    let live = true;
    api
      .getApplicationConfig()
      .then((value) => {
        if (!live) return;
        if (value.status === "READY" && value.config) {
          setServerTypes(value.config.serverTypes || []);
          setServiceExecutionPriorities(
            (value.config.serviceExecutionPriorities || []).map((item) => ({
              serviceType: item.serviceType,
              priority: item.priority ?? null,
            })),
          );
          setLibraryExecutionPriorities(
            (value.config.libraryExecutionPriorities || []).map((item) => ({
              libraryName: item.libraryName,
              priority: item.priority ?? null,
            })),
          );
          setApplicationConfigVersion(value.config.schemaVersion);
          setConfigError(null);
        } else {
          setServerTypes([]);
          setApplicationConfigVersion(undefined);
          setConfigError(
            value.error?.message || "Конфигурация типов серверов недоступна.",
          );
        }
      })
      .catch(
        () => live && setConfigError("Конфигурация типов серверов недоступна."),
      );
    return () => {
      live = false;
    };
  }, [api]);

  useEffect(() => {
    let live = true;
    if (!projectOpen) {
      setCredentialStatus(null);
      return () => {
        live = false;
      };
    }
    if (!api.getSessionCredentialStatus)
      return () => {
        live = false;
      };
    api
      .getSessionCredentialStatus()
      .then((value) => live && setCredentialStatus(value))
      .catch(() => live && setCredentialStatus(null));
    return () => {
      live = false;
    };
  }, [api, projectOpen, result.root]);

  useEffect(() => {
    let live = true;
    if (!projectOpen || !api.getExecutionNodeContext) {
      setExecutionNode(null);
      return () => {
        live = false;
      };
    }
    api
      .getExecutionNodeContext()
      .then((value) => live && setExecutionNode(value))
      .catch(() => live && setExecutionNode(null));
    return () => {
      live = false;
    };
  }, [api, projectOpen, result.root, commandCount]);

  useEffect(() => {
    let live = true;
    if (!projectOpen) setServiceConfigurationPreview(undefined);
    if (commandCount === 0) {
      setServiceConfigurationPreviewError("");
    }
    const revision = result.managed?.projectRevision;
    const runtimeDigest = executionNode?.runtimeDigest;
    if (
      !projectOpen ||
      !revision ||
      !result.root ||
      executionNode?.status !== "READY" ||
      !runtimeDigest ||
      !api.getServiceConfigurationPreview
    )
      return () => {
        live = false;
      };
    const root = result.root;
    const selectionKind = executionNode.selectionKind;
    const selectedHostId = executionNode.selectedHostId;
    const safeLabel = executionNode.safeLabel;
    const requestKey = JSON.stringify([
      root,
      revision,
      runtimeDigest,
      selectionKind,
      selectedHostId,
      safeLabel,
    ]);
    let request = servicePreviewRequests.current.get(requestKey);
    // A draft can reuse the saved revision's pending or completed request.
    // Keep listening when commandCount changes; never start Core for a draft.
    if (!request && commandCount !== 0)
      return () => {
        live = false;
      };
    if (!request) {
      request = api.getServiceConfigurationPreview();
      servicePreviewRequests.current.clear();
      servicePreviewRequests.current.set(requestKey, request);
      const pending = request;
      const clear = () => {
        if (servicePreviewRequests.current.get(requestKey) === pending)
          servicePreviewRequests.current.delete(requestKey);
      };
      void pending.then((value) => {
        if (
          value.projectRevision !== revision ||
          value.runtimeDigest !== runtimeDigest
        )
          clear();
      }, clear);
    }
    request
      .then((value) => {
        if (live && value.diagnostic) {
          const { Code, SafeMessage } = value.diagnostic;
          const valid = /^[A-Z][A-Z0-9_]{0,95}$/u.test(Code) && typeof SafeMessage === "string" && SafeMessage.length <= 512;
          setServiceConfigurationPreviewError(valid
            ? `Core-проекция недоступна. Код: ${Code}. ${SafeMessage}`
            : "Core-проекция недоступна: некорректная диагностика ответа.");
          return;
        }
        if (
          live &&
          (value.projectRevision !== revision ||
            value.runtimeDigest !== runtimeDigest)
        ) {
          setServiceConfigurationPreviewError(
            "Core вернул проекцию другой ревизии или runtime. Проверьте сервер, чтобы повторить получение.",
          );
          return;
        }
        if (
          live &&
          value.projectRevision === revision &&
          value.runtimeDigest === runtimeDigest
        )
          setServiceConfigurationPreview((previous) => {
            const deploymentTypes = Object.fromEntries(Object.entries(result.managed?.deployments || {}).map(([id, item]) => [id, item.serviceType]));
            const displayServices = previous?.root === root && previous.projectId === result.project?.id
              ? Object.fromEntries(Object.entries(previous.displayServices).filter(([id]) =>
                  deploymentTypes[id] && deploymentTypes[id] === previous.deploymentTypes[id])) : {};
            for (const [id, service] of Object.entries(value.services)) {
              const old = displayServices[id];
              const members = { ...old?.members };
              for (const [member, settings] of Object.entries(service.members))
                members[member] = retainResolvedPreviewValues(members[member], settings);
              displayServices[id] = { configuration: retainResolvedPreviewValues(old?.configuration, service.configuration), members };
            }
            return { value, displayServices, deploymentTypes, projectId: result.project?.id,
              root, selectionKind, selectedHostId, safeLabel };
          });
      })
      .catch((reason: unknown) => {
        if (live) {
          const safeCode = String(reason).match(
            /\b(SERVICE_CONFIGURATION_PREVIEW_(?:UNAVAILABLE|UNSUPPORTED|STALE|RESPONSE_INVALID|INPUT_INVALID)|PROJECT_REVISION_CHANGED|EXECUTION_RUNTIME_IDENTITY_UNCONFIRMED)\b/,
          )?.[1];
          setServiceConfigurationPreviewError(
            `Core-проекция недоступна для текущей сохранённой ревизии.${safeCode ? ` Код: ${safeCode}.` : ""} Проверьте сервер, чтобы повторить получение.`,
          );
        }
      });
    return () => {
      live = false;
    };
  }, [
    api,
    servicePreviewAttempt,
    projectOpen,
    result.root,
    result.managed?.projectRevision,
    commandCount,
    executionNode?.status,
    executionNode?.runtimeDigest,
    executionNode?.selectionKind,
    executionNode?.selectedHostId,
    executionNode?.safeLabel,
  ]);

  useEffect(() => {
    let live = true;
    if (!projectOpen || !api.getInstallationState) {
      setInstallationState(undefined);
      setInstallationPlan(undefined);
      return () => {
        live = false;
      };
    }
    api
      .getInstallationState()
      .then((value) => live && setInstallationState(value))
      .catch(() => live && setInstallationState(undefined));
    return () => {
      live = false;
    };
  }, [
    api,
    projectOpen,
    result.root,
    result.managed?.projectRevision,
    commandCount,
    executionNode?.status,
    verification.status,
    verification.error?.code,
  ]);

  useEffect(() => {
    let live = true;
    const planId = installationState?.plan.planId;
    if (!planId || !api.getInstallationPlan) {
      setInstallationPlan(undefined);
      return () => {
        live = false;
      };
    }
    api
      .getInstallationPlan(planId)
      .then((value) => live && setInstallationPlan(value))
      .catch(() => live && setInstallationPlan(undefined));
    return () => {
      live = false;
    };
  }, [api, installationState?.plan.planId]);

  const clearDraft = () => {
    setImportReview(false);
    setImportCompleted(false);
    setEdit(null);
    setEditError(null);
    setSessionId("");
    setCommandCount(0);
    setIntents([]);
    setReviewOpen(false);
    setServiceFormEpoch((current) => current + 1);
  };
  const resetTopologySelection = () => {
    setTopologyTab("services");
    setSelectedTopologyDeployment("");
    setSelectedTopologyHost("");
    setServicesView("list");
    setSelectedServiceDeployment("");
    setSelectedServiceMember("");
    setCertificateReturn(null);
    endpointPreviewRequest.current += 1;
    setEndpointPreview(undefined);
    setVerifiedPKI(undefined);
    setInstallationTab("summary");
    setInstallationPlan(undefined);
  };
  const clearRefreshFailure = () => {
    setRefreshRequired(false);
    setRefreshRoot("");
    setRefreshError("");
  };
  const open = async () => {
    if (!confirmApplicationExit()) return;
    setLoading(true);
    try {
      const next = await api.chooseProject();
      setResult(next);
      clearRefreshFailure();
      resetTopologySelection();
      setPage("project");
    } finally {
      setLoading(false);
    }
  };
  const chooseParent = async () => {
    const selected = await api.chooseProjectParent();
    if (selected) {
      setParent(selected);
      setSeparator("\\");
    }
  };
  const updateDestination = (value: string) => {
    setParent("");
    setRoot(value);
  };
  const adoptDestinationParent = () => {
    const index = Math.max(root.lastIndexOf("\\"), root.lastIndexOf("/"));
    if (index >= 0) {
      setParent(root.slice(0, index));
      setSeparator(root[index]);
    }
  };
  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!name.trim()) {
      setNameRequired(true);
      return;
    }
    if (nameError) return;
    setCreating(true);
    setCreateError(null);
    try {
      const next = await api.createProject({
        projectRoot: destination,
        displayName: name,
        compatibilitySourceId: "default",
      });
      if (next.status !== "OPEN") {
        setCreateError(
          next.error || {
            code: "PROJECT_CREATE_FAILED",
            message: "Не удалось создать проект.",
          },
        );
        return;
      }
      setResult(next);
      clearRefreshFailure();
      resetTopologySelection();
      setProjectDialog(false);
      setPage("project");
      setName("");
      setRoot("");
      setParent("");
      setSeparator("\\");
      setNameRequired(false);
    } catch {
      setCreateError({
        code: "PROJECT_CREATE_UNAVAILABLE",
        message: "Не удалось создать проект. Попробуйте снова.",
      });
    } finally {
      setCreating(false);
    }
  };
  const close = async () => {
    if (!confirmApplicationExit()) return;
    setResult(await api.closeProject());
    clearRefreshFailure();
    resetTopologySelection();
    setPage("project");
  };
  const refreshBundleUpdate = async () => {
    if (!api.chooseRuntimeBundleUpdate) return;
    setBundleBusy(true);
    try {
      setBundleUpdate(await api.chooseRuntimeBundleUpdate());
    } finally {
      setBundleBusy(false);
    }
  };
  const confirmBundleUpdate = async () => {
    if (!api.confirmRuntimeBundleUpdate || !bundleUpdate?.previewId) return;
    setBundleBusy(true);
    try {
      const next = await api.confirmRuntimeBundleUpdate(bundleUpdate.previewId);
      setBundleUpdate(next);
      if (next.status === "UPDATED" && result.root)
        setResult(await api.openProject(result.root));
    } finally {
      setBundleBusy(false);
    }
  };
  const [lastNodeCheck, setLastNodeCheck] = useState<{
    binding: string;
    readiness: ExecutionNodeReadiness;
  } | null>(null);
  const nodeCheckBinding = (context: ExecutionNodeContext | null) =>
    JSON.stringify([
      result.root,
      context?.selectionKind,
      context?.safeLabel,
      context?.selectedHostId,
      context?.runtimeDigest,
      credentialStatus?.expiresAt,
      credentialStatus?.sshMode,
      credentialStatus?.status,
    ]);
  const serverTransportBinding = JSON.stringify(
    Object.entries(managed?.servers || {}).sort(([a], [b]) => a.localeCompare(b))
      .map(([id, server]) => [id, server.address, server.sshPort ?? 22]),
  );
  useEffect(
    () => setServerInformation({}),
    [
      result.root,
      result.project?.id,
      serverTransportBinding,
      credentialStatus?.expiresAt,
      credentialStatus?.status,
      credentialStatus?.sshMode,
    ],
  );
  const informationBinding = JSON.stringify([
    result.root,
    result.project?.id,
    result.managed?.projectRevision,
    credentialStatus?.expiresAt,
    credentialStatus?.status,
    credentialStatus?.sshMode,
    executionNode?.selectedHostId,
    executionNode?.selectionKind,
    executionNode?.safeLabel,
  ]);
  const informationBindingRef = useRef(informationBinding);
  informationBindingRef.current = informationBinding;
  const verificationRuntimeRef = useRef(executionNode?.runtimeDigest);
  verificationRuntimeRef.current = executionNode?.runtimeDigest;
  const [nodePreparation, setNodePreparation] = useState<{
    binding: string; value: ExecutionNodePreparation; progress?: PreparationProgress;
  } | null>(null);
  const currentPreparation = nodePreparation?.binding === informationBinding
    ? nodePreparation.value : null;
  const nodeReadiness = lastNodeCheck?.binding === nodeCheckBinding(executionNode)
    ? lastNodeCheck.readiness : { status: executionNode?.status || "NOT_CONFIGURED" };
  const nodeStatus = executionNodeCombinedStatus(nodeReadiness, currentPreparation);
  const showCoreStatus = executionReady && (!coreProjectionReady || !!serviceConfigurationPreviewError) &&
    (!currentPreparation || ["PREPARED", "READY"].includes(currentPreparation.status));
  const coreUnavailable = !executionNode?.runtimeDigest || !managed?.projectRevision;
  const nodeDisplayStatus: ExecutionNodeCombinedStatus = showCoreStatus
    ? {
        label: serviceConfigurationPreviewError ? "Ошибка получения данных Core" : coreUnavailable ? "Данные Core недоступны" : "Получение данных Core…",
        tone: serviceConfigurationPreviewError || coreUnavailable ? "danger" : "warning",
      }
    : { ...nodeStatus, progress: currentPreparation?.status === "PREPARING" ? nodePreparation?.progress : undefined };
  const probeServerInformation = useCallback(
    (hostId: string) => {
      if (!api.probeServerInformation)
        throw new Error("SERVER_INFORMATION_UNAVAILABLE");
      return api.probeServerInformation(hostId);
    },
    [api],
  );
  const checkServerInformation = async (probeId: string) => {
    if (!api.checkServerInformation)
      throw new Error("SERVER_INFORMATION_UNAVAILABLE");
    const binding = informationBindingRef.current;
    const info = await api.checkServerInformation(probeId);
    if (binding !== informationBindingRef.current)
      throw new Error("SERVER_INFORMATION_BINDING_CHANGED");
    if (info.hostId)
      setServerInformation((current) => ({ ...current, [info.hostId!]: info }));
    if (
      info.status === "CHECKED" &&
      info.hostId === executionNode?.selectedHostId
    ) {
      // Runtime readiness is independent and may take longer than SSH facts.
      void checkExecutionNode().catch(() => {});
    }
    return info;
  };
  const inspectOrphanRun = async () => {
    if (!api.inspectOrphanRun) return;
    setBundleBusy(true);
    try {
      const inspected = await api.inspectOrphanRun();
      setOrphanRun(inspected);
      if (
        ["RESOLVED", "NONE"].includes(inspected.status) &&
        api.chooseRuntimeBundleUpdate
      ) {
        setBundleUpdate(await api.chooseRuntimeBundleUpdate());
      }
    } finally {
      setBundleBusy(false);
    }
  };
  const refreshInstallationState = async () => {
    if (!api.getInstallationState) return;
    const next = await api.getInstallationState();
    setInstallationState(next);
  };
  const attachOrphanRun = async () => {
    if (!orphanRun) return;
    const current = orphanRun.status === "CURRENT" && !!orphanRun.runId;
    if (
      (current && !api.getInstallationRun) ||
      (!current && (!api.attachOrphanRun || !orphanRun.recoveryId))
    )
      return;
    setBundleBusy(true);
    try {
      const operation = current
        ? await api.getInstallationRun!(orphanRun.runId!)
        : await api.attachOrphanRun!(orphanRun.recoveryId!);
      if (operation.status !== "READY" || !operation.run) {
        const needsVaultPassword =
          operation.error?.code === "VAULT_APPLY_RECOVERY_PASSWORD_REQUIRED";
        const needsVaultAdmin =
          operation.error?.code === "VAULT_APPLY_CLEANUP_ADMIN_REQUIRED";
        setOrphanRun({
          ...orphanRun,
          status: needsVaultPassword || needsVaultAdmin ? "FOUND" : "BLOCKED",
          vaultRecoveryPasswordRequired: needsVaultPassword,
          error: operation.error,
        });
        return;
      }
      if (
        installationSubscriptionRef.current &&
        api.unsubscribeInstallationRun
      ) {
        await api.unsubscribeInstallationRun(
          installationSubscriptionRef.current,
        );
      }
      installationSubscriptionRef.current = "";
      setInstallationSubscription("");
      setInstallationRun(operation);
      setInstallationEvents([]);
      const recoveredPlan = operation.plan as InstallationPlanOperation["plan"];
      setRunPlan(recoveredPlan);
      activeRunIdRef.current = operation.run.runId;
      lastRecoveryCursorRef.current.delete(operation.run.runId);
      runProgressRef.current = beginRunProgress(
        operation.run.runId,
        recoveredPlan,
      );
      setRunProgress(runProgressRef.current);
      setPage("installation");
      setInstallationTab(operation.result ? "result" : "execution");
      setOrphanRun(null);
      if (api.subscribeInstallationRun) {
        const subscription = await api.subscribeInstallationRun(
          operation.run.runId,
          0,
        );
        installationSubscriptionRef.current = subscription.subscriptionId || "";
        setInstallationSubscription(installationSubscriptionRef.current);
      }
    } finally {
      setBundleBusy(false);
    }
  };
  const installationOrderRef = useRef<string[]>([]);
  const installationLibraryOrderRef = useRef<string[]>([]);
  const [installationSkippedServices, setInstallationSkippedServices] =
    useState<string[]>([]);
  const [installationSkipInfraVerify, setInstallationSkipInfraVerify] =
    useState(false);
  useEffect(() => {
    setInstallationSkippedServices([]);
    setInstallationSkipInfraVerify(false);
  }, [result.root]);
  const installationSkippedLibrariesRef = useRef<string[]>([]);
  const createInstallationPlan = async (
    deploymentOrder: string[],
    executionMode: InstallationExecutionMode = "FULL_PROJECT",
    skipInfrastructureVerify = false,
    applicationLibraryOrder: string[] = [],
    skipApplicationLibraries: string[] = [],
    skipServiceDeployments: string[] = [],
  ) => {
    if (
      ["STARTING", "RUNNING", "CANCELLING"].includes(
        installationRun?.run?.state || "",
      )
    )
      return;
    if (!api.createInstallationPlan && !api.createInstallationPlanForMode)
      return;
    setInstallationBusy(true);
    installationOrderRef.current = deploymentOrder;
    installationLibraryOrderRef.current = applicationLibraryOrder;
    installationSkippedLibrariesRef.current = skipApplicationLibraries;
    setInstallationSkippedServices(skipServiceDeployments);
    setInstallationSkipInfraVerify(skipInfrastructureVerify);
    try {
      const operation: InstallationPlanOperation =
        api.createInstallationPlanForMode
          ? await api.createInstallationPlanForMode({
              executionMode,
              deploymentOrder,
              ...(applicationLibraryOrder.length
                ? { applicationLibraryOrder }
                : {}),
              applicationVaultSources:
                executionMode === "FULL_PROJECT"
                  ? installationVaultSources
                  : {},
              skipInfrastructureVerify,
              ...(skipServiceDeployments.length
                ? { skipServiceDeployments }
                : {}),
              ...(skipApplicationLibraries.length
                ? { skipApplicationLibraries }
                : {}),
            })
          : executionMode === "FULL_PROJECT" &&
              !skipApplicationLibraries.length &&
              !skipServiceDeployments.length &&
              !Object.keys(installationVaultSources).length &&
              api.createInstallationPlan
            ? await api.createInstallationPlan(deploymentOrder)
            : {
                status: "BLOCKED",
                error: {
                  code: "EXECUTION_MODE_RUNTIME_UNSUPPORTED",
                  message:
                    "Режим библиотек не поддерживается текущим transport. Полная установка не запущена.",
                },
              };
      setInstallationPlan(operation);
      if (operation.plan && !operation.error) {
        // A new plan supersedes an earlier failed attempt without a run.
        // Preserve actual run history and its observation/result errors.
        setInstallationRun((current) =>
          current?.run ? current : undefined,
        );
      }
      await refreshInstallationState();
      setInstallationTab("plan");
    } finally {
      setInstallationBusy(false);
    }
  };
  const approveInstallationPlan = async (
    planId: string,
    acknowledgements: string[],
  ) => {
    if (
      ["STARTING", "RUNNING", "CANCELLING"].includes(
        installationRun?.run?.state || "",
      )
    )
      return;
    if (!api.approveAndStartInstallation && !api.approveInstallationPlan) return;
    setInstallationBusy(true);
    try {
      if (
        (installationPlan?.plan?.executionMode || "FULL_PROJECT") !==
        installationExecutionMode
      ) {
        if (!api.createInstallationPlanForMode) return;
        const skippedLibraries =
          installationPlan?.plan?.skipApplicationLibraries ??
          installationSkippedLibrariesRef.current;
        const fresh = await api.createInstallationPlanForMode({
          executionMode: installationExecutionMode,
          skipInfrastructureVerify: installationSkipInfraVerify,
          deploymentOrder: installationOrderRef.current,
          ...(installationSkippedServices.length
            ? { skipServiceDeployments: installationSkippedServices }
            : {}),
          ...(installationLibraryOrderRef.current.length
            ? { applicationLibraryOrder: installationLibraryOrderRef.current }
            : {}),
          applicationVaultSources:
            installationExecutionMode === "FULL_PROJECT"
              ? installationVaultSources
              : {},
          ...(skippedLibraries.length
            ? { skipApplicationLibraries: skippedLibraries }
            : {}),
        });
        setInstallationPlan(fresh);
        const previous = installationPlan?.plan;
        const next = fresh.plan;
        if (
          !next ||
          next.status !== "EXECUTABLE" ||
          fresh.error ||
          installationExecutionMode === "FULL_PROJECT" ||
          next.executionNodeId !== previous?.executionNodeId ||
          JSON.stringify(next.runtime) !== JSON.stringify(previous?.runtime) ||
          next.projectRevision !== previous?.projectRevision ||
          next.acknowledgements.some(
            (item) =>
              !previous.acknowledgements.some(
                (old) =>
                  old.code === item.code &&
                  old.summary === item.summary &&
                  acknowledgements.includes(item.code),
              ),
          )
        ) {
          await refreshInstallationState();
          return;
        }
        planId = next.id;
        acknowledgements = next.acknowledgements.map((item) => item.code);
      }
      if (api.approveAndStartInstallation) {
        await startApprovedInstallation(planId, acknowledgements);
        return;
      }
      const operation = await api.approveInstallationPlan!(
        planId,
        acknowledgements,
      );
      setInstallationPlan(operation);
      if (operation.error) setApprovalErrorAttempt((attempt) => attempt + 1);
      await refreshInstallationState();
    } finally {
      setInstallationBusy(false);
    }
  };
  const startApprovedInstallation = async (
    planId: string,
    acknowledgements?: string[],
  ) => {
    if (
      ["STARTING", "RUNNING", "CANCELLING"].includes(
        installationRun?.run?.state || "",
      )
    )
      return;
    if (
      acknowledgements
        ? !api.approveAndStartInstallation
        : !api.startApprovedInstallation
    ) return;
    setInstallationBusy(true);
    setInstallationStarting(true);
    try {
      const operation = acknowledgements
        ? await api.approveAndStartInstallation!(planId, acknowledgements)
        : await api.startApprovedInstallation!(planId);
      const operationPlan = operation.plan as InstallationPlanOperation["plan"];
      if (acknowledgements && !operation.run) {
        const current = operationPlan
          ? { status: "PLAN_REVIEW" as const, plan: operationPlan }
          : await api.getInstallationPlan?.(planId);
        setInstallationPlan({
          ...current,
          status: current?.status || "BLOCKED",
          error: operation.error,
        });
        setApprovalErrorAttempt((attempt) => attempt + 1);
        await refreshInstallationState();
        return;
      }
      if (operation.status === "BLOCKED" && api.getInstallationPlan) {
        setInstallationPlan(await api.getInstallationPlan(planId));
      }
      setInstallationRun(operation);
      setInstallationEvents([]);
      setRunPlan(operation.run ? operationPlan || installationPlan?.plan : undefined);
      activeRunIdRef.current = operation.run?.runId || "";
      runProgressRef.current = operation.run
        ? beginRunProgress(operation.run.runId, operationPlan || installationPlan?.plan)
        : undefined;
      setRunProgress(runProgressRef.current);
      setInstallationTab("execution");
      if (operation.run && api.subscribeInstallationRun) {
        if (
          installationSubscriptionRef.current &&
          api.unsubscribeInstallationRun
        ) {
          await api.unsubscribeInstallationRun(
            installationSubscriptionRef.current,
          );
          installationSubscriptionRef.current = "";
        }
        const subscription = await api.subscribeInstallationRun(
          operation.run.runId,
          0,
        );
        installationSubscriptionRef.current = subscription.subscriptionId || "";
        setInstallationSubscription(installationSubscriptionRef.current);
      }
      await refreshInstallationState();
    } finally {
      setInstallationStarting(false);
      setInstallationBusy(false);
    }
  };
  const cancelInstallationRun = async (runId: string) => {
    if (!api.cancelInstallationRun) return;
    setInstallationBusy(true);
    try {
      const operation = await api.cancelInstallationRun(runId);
      setInstallationRun({
        ...operation,
        run: operation.run ?? installationRun?.run,
      } as InstallationRunOperation);
      if (operation.status !== "BLOCKED") {
        setInstallationPlan(undefined);
        await refreshInstallationState();
      }
    } finally {
      setInstallationBusy(false);
    }
  };
  const setOutputEncryptionPassword = async (
    password: string,
    confirm: string,
  ) => {
    if (!api.setSecretOutputEncryptionPassword)
      throw new Error("SECRET_OUTPUT_UNAVAILABLE");
    await api.setSecretOutputEncryptionPassword(password, confirm);
    setOutputDelivery((previous) =>
      previous?.error?.code === "SECRET_OUTPUT_PASSWORD_REQUIRED"
        ? undefined
        : previous,
    );
    if (installationPlan?.plan?.id && api.getInstallationPlan) {
      setInstallationPlan(
        await api.getInstallationPlan(installationPlan.plan.id),
      );
    }
  };
  const refreshSecretOutputs = useCallback(async () => {
    if (!api.listPendingSecretOutputs) return;
    try {
      setSecretOutputPackages(await api.listPendingSecretOutputs());
    } catch {
      setSecretOutputPackages(secretOutputListingUnavailable());
    }
  }, [api]);
  const deliverSecretOutputs = useCallback(
    async (runId: string, manual: boolean, deploymentId?: string) => {
      if (!api.listPendingSecretOutputs) return;
      let pending: SecretOutputPackagesOperation;
      try {
        pending = await api.listPendingSecretOutputs();
      } catch {
        setSecretOutputPackages(secretOutputListingUnavailable());
        return;
      }
      setSecretOutputPackages(pending);
      if (pending.status !== "READY") return;
      const candidates = [...(pending.packages || [])];
      let cursor = pending.nextCursor;
      const seen = new Set<string>();
      for (let page = 1; cursor && page < 128; page++) {
        if (seen.has(cursor)) break;
        seen.add(cursor);
        let next: SecretOutputPackagesOperation;
        try {
          next = await api.listPendingSecretOutputs(cursor);
        } catch {
          setSecretOutputPackages(secretOutputListingUnavailable());
          return;
        }
        if (next.status !== "READY") break;
        candidates.push(...(next.packages || []));
        cursor = next.nextCursor;
      }
      for (const item of candidates) {
        if (
          (!manual && item.sourceRunId !== runId) ||
          (deploymentId && item.deploymentId !== deploymentId) ||
          item.state === "LOCAL_DELIVERED"
        )
          continue;
        if (!api.deliverPendingSecretOutput) break;
        try {
          const delivery = await api.deliverPendingSecretOutput(item.packageId);
          setOutputDelivery(delivery);
          if (delivery.status !== "DELIVERED") break;
        } catch {
          setOutputDelivery(secretOutputDeliveryUnavailable());
          return;
        }
      }
      try {
        setSecretOutputPackages(await api.listPendingSecretOutputs());
      } catch {
        setSecretOutputPackages(secretOutputListingUnavailable());
      }
    },
    [api],
  );
  const outputProjectKey = JSON.stringify([result.root, result.project?.id]);
  const outputProjectRef = useRef(outputProjectKey);
  useEffect(() => {
    outputProjectRef.current = outputProjectKey;
  }, [outputProjectKey]);
  const collectAndDeliverSecretOutputs = useCallback(
    (runId: string, manual = false, deploymentId?: string) => {
      const projectKey = outputProjectRef.current;
      const attempt = outputDeliveryQueue.current.then(async () => {
        if (
          outputProjectRef.current !== projectKey ||
          (deploymentId && activeRunIdRef.current !== runId)
        )
          return;
        await deliverSecretOutputs(runId, manual, deploymentId);
      });
      outputDeliveryQueue.current = attempt.catch(() => {});
      return attempt;
    },
    [deliverSecretOutputs],
  );
  const outputRun = installationRun?.run;
  useEffect(() => {
    if (
      !outputRun?.runId ||
      installationRun?.reconnected ||
      installationRun?.cancelUnconfirmed ||
      !["SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"].includes(
        outputRun.state,
      ) ||
      lastAutoDeliveryRunId.current === outputRun.runId
    )
      return;
    lastAutoDeliveryRunId.current = outputRun.runId;
    void collectAndDeliverSecretOutputs(outputRun.runId).catch(() =>
      setOutputDelivery(secretOutputDeliveryUnavailable()),
    );
  }, [
    outputRun,
    installationRun?.reconnected,
    installationRun?.cancelUnconfirmed,
    collectAndDeliverSecretOutputs,
  ]);
  const recoverInstallationRunEvents = useCallback(
    async (runId: string, afterSequence: number) => {
      if (
        !api.subscribeInstallationRun ||
        !api.unsubscribeInstallationRun ||
        resyncingRunIdRef.current === runId
      )
        return;
      const lastAttempt = lastRecoveryCursorRef.current.get(runId);
      if (lastAttempt !== undefined && afterSequence <= lastAttempt) return;
      lastRecoveryCursorRef.current.set(runId, afterSequence);
      resyncingRunIdRef.current = runId;
      const previous = installationSubscriptionRef.current;
      installationSubscriptionRef.current = "";
      setInstallationSubscription("");
      try {
        if (previous) await api.unsubscribeInstallationRun(previous);
        const subscription = await api.subscribeInstallationRun(
          runId,
          afterSequence,
        );
        if (
          subscription.status === "SUBSCRIBED" &&
          subscription.subscriptionId
        ) {
          installationSubscriptionRef.current = subscription.subscriptionId;
          setInstallationSubscription(subscription.subscriptionId);
        } else if (api.getInstallationRun) {
          setInstallationRun(await api.getInstallationRun(runId));
        }
      } catch {
        if (api.getInstallationRun)
          void api
            .getInstallationRun(runId)
            .then(setInstallationRun)
            .catch(() => {});
      } finally {
        resyncingRunIdRef.current = "";
      }
    },
    [api],
  );
  useEffect(() => {
    if (!api.subscribeInstallationRunEvents) return undefined;
    return api.subscribeInstallationRunEvents(
      (value: {
        subscriptionId?: string;
        event?: InstallationEventView;
        errorCode?: string;
      }) => {
        if (!value.event) {
          if (
            value.errorCode === "OBSERVER_HISTORY_GAP" &&
            activeRunIdRef.current &&
            api.getInstallationRun
          ) {
            void api
              .getInstallationRun(activeRunIdRef.current)
              .then(setInstallationRun)
              .catch(() => {});
          }
          if (
            value.errorCode === "OBSERVER_SUBSCRIBER_SLOW" &&
            activeRunIdRef.current
          ) {
            void recoverInstallationRunEvents(
              activeRunIdRef.current,
              runProgressRef.current?.lastContiguousSequence || 0,
            );
          }
          return;
        }
        const subscriptionMatches =
          value.subscriptionId === installationSubscriptionRef.current;
        if (
          !subscriptionMatches &&
          value.event.runId !== activeRunIdRef.current
        )
          return;
        const { runId, eventType, safeMessage, status, serviceDeployment } =
          value.event;
        if (
          runId === activeRunIdRef.current &&
          eventType === "DIAGNOSTIC" &&
          status === "RUNNING" &&
          safeMessage === "diagnostic: SECRET_OUTPUT_READY" &&
          serviceDeployment
        ) {
          if (earlyOutputDeliveries.current.runId !== runId)
            earlyOutputDeliveries.current = { runId, deployments: new Set() };
          const attempts = earlyOutputDeliveries.current.deployments;
          if (!attempts.has(serviceDeployment)) {
            attempts.add(serviceDeployment);
            void collectAndDeliverSecretOutputs(
              runId,
              false,
              serviceDeployment,
            ).catch(() => setOutputDelivery(secretOutputDeliveryUnavailable()));
          }
        }
        setInstallationEvents((current) => {
          if (current.some((event) => event.sequence === value.event!.sequence))
            return current;
          return [...current, value.event!].sort(
            (left, right) => left.sequence - right.sequence,
          );
        });
        const previousProgress = runProgressRef.current;
        const nextProgress = previousProgress
          ? observeRunEvent(previousProgress, value.event)
          : undefined;
        if (nextProgress) {
          runProgressRef.current = nextProgress;
          setRunProgress(nextProgress);
          if (nextProgress.pendingSequences.length > 0) {
            void recoverInstallationRunEvents(
              value.event.runId,
              nextProgress.lastContiguousSequence,
            );
          }
        }
        if (
          ["SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"].includes(
            value.event.status,
          ) &&
          api.getInstallationRun
        ) {
          void api
            .getInstallationRun(value.event.runId)
            .then((next) => {
              setInstallationRun(next);
              if (next.reconnected && next.result) setInstallationTab("result");
            })
            .catch(() => {});
        }
      },
    );
  }, [
    api,
    collectAndDeliverSecretOutputs,
    installationSubscription,
    recoverInstallationRunEvents,
  ]);
  useEffect(
    () => () => {
      if (installationSubscriptionRef.current && api.unsubscribeInstallationRun)
        void api.unsubscribeInstallationRun(
          installationSubscriptionRef.current,
        );
    },
    [api],
  );
  useEffect(() => {
    if (
      installationRun?.cancelUnconfirmed ||
      !api.unsubscribeInstallationRun ||
      !["SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"].includes(
        installationRun?.run?.state || "",
      )
    )
      return;
    const terminalRun = installationRun!.run!;
    if (
      runProgress?.runId === terminalRun.runId &&
      runProgress.lastContiguousSequence < terminalRun.sequence
    ) {
      // Let the current replay drain instead of replacing it for each event.
      if (
        installationSubscription &&
        lastRecoveryCursorRef.current.has(terminalRun.runId)
      )
        return;
      void recoverInstallationRunEvents(
        terminalRun.runId,
        runProgress.lastContiguousSequence,
      );
      return;
    }
    if (!installationSubscription) return;
    void api.unsubscribeInstallationRun(installationSubscription);
    installationSubscriptionRef.current = "";
    setInstallationSubscription("");
  }, [
    api,
    installationSubscription,
    installationRun,
    runProgress,
    recoverInstallationRunEvents,
  ]);
  useEffect(() => {
    if (
      !["execution", "result"].includes(installationTab) ||
      !installationRun?.run ||
      !api.getInstallationRun
    )
      return;
    api
      .getInstallationRun(installationRun.run.runId)
      .then(setInstallationRun)
      .catch(() => {});
  }, [api, installationRun?.run?.runId, installationTab]);
  useEffect(() => {
    const runId = installationRun?.run?.runId;
    if (
      !runId ||
      !api.getInstallationRun ||
      (!installationRun?.cancelUnconfirmed &&
        !["STARTING", "RUNNING", "CANCELLING"].includes(
          installationRun?.run?.state || "",
        ))
    )
      return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const next = await api.getInstallationRun!(runId);
        if (!disposed && next.status === "READY" && next.run?.runId === runId) {
          setInstallationRun(next);
          if (
            !next.cancelUnconfirmed &&
            ["SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"].includes(
              next.run.state,
            )
          ) {
            if (next.reconnected) setInstallationTab("result");
            return;
          }
        }
      } catch {
        // An observation failure does not change the remote execution state.
      }
      if (!disposed) timer = setTimeout(() => void refresh(), 2000);
    };
    timer = setTimeout(() => void refresh(), 2000);
    return () => {
      disposed = true;
      clearTimeout(timer);
    };
  }, [
    api,
    installationRun?.run?.runId,
    installationRun?.run?.state,
    installationRun?.cancelUnconfirmed,
  ]);
  const chooseExportParent = async () => {
    if (!api.chooseProjectExportParent) return;
    const selected = await api.chooseProjectExportParent();
    if (selected) setExportParent(selected);
  };
  const previewExport = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!api.planProjectExport) return;
    setExportBusy(true);
    try {
      setExportOperation(await api.planProjectExport(exportParent, exportName));
    } finally {
      setExportBusy(false);
    }
  };
  const commitExport = async () => {
    const digest = exportOperation?.plan?.planDigest;
    if (!api.commitProjectExport || !digest) return;
    setExportBusy(true);
    try {
      const next = await api.commitProjectExport(digest);
      setExportOperation(next);
      if (next.status === "EXPORTED") {
        setExportParent("");
        setExportName("");
      }
    } finally {
      setExportBusy(false);
    }
  };
  const openExport = () => {
    setExportOperation(null);
    setExportDialog(true);
  };
  const reopenExport = async () => {
    const exportedRoot = exportOperation?.result?.destinationRoot;
    if (!exportedRoot) return;
    setExportBusy(true);
    try {
      const next = await api.openProject(exportedRoot);
      if (next.status === "OPEN") {
        setResult(next);
        clearRefreshFailure();
        resetTopologySelection();
        setExportDialog(false);
        setPage("project");
        return;
      }
      setExportOperation((current) =>
        current
          ? {
              ...current,
              error: next.error ?? {
                code: "EXPORTED_PROJECT_OPEN_FAILED",
                message: "Экспорт создан, но открыть его не удалось.",
              },
            }
          : current,
      );
    } finally {
      setExportBusy(false);
    }
  };

  const appendStructuralIntent = async (
    intent: StructuralIntent,
  ): Promise<boolean> => {
    if (commandCount >= 16) {
      setEditError({
        code: "EDIT_COMMAND_LIMIT_EXCEEDED",
        message: "В одном черновике допускается не более 16 изменений.",
      });
      return false;
    }
    setEditBusy(true);
    let id = sessionId;
    let created = false;
    try {
      if (!id) {
        const started = await api.startEditSession();
        if (started.error || !started.session?.sessionId) {
          setEdit(started);
          setEditError(
            started.error || {
              code: "EDIT_SESSION_UNAVAILABLE",
              message: "Не удалось начать черновик изменений.",
            },
          );
          return false;
        }
        id = started.session.sessionId;
        created = true;
        setEdit(started);
        setSessionId(id);
      }
      const next = await api.appendEditCommand(id, intent);
      if (next.error || !next.session) {
        const appendError = next.error || {
          code: "EDIT_COMMAND_BLOCKED",
          message: "Изменение не добавлено в черновик.",
        };
        if (created) {
          await api.discardEditSession(id);
          clearDraft();
        } else {
          setEdit(next);
        }
        setEditError(appendError);
        return false;
      }
      setEdit(next);
      setEditError(null);
      setSessionId(id);
      setCommandCount(next.session.commandCount);
      setIntents((current) => [...current, intent]);
      endpointPreviewRequest.current += 1;
      setEndpointPreview({ status: "STALE" });
      setVerifiedPKI({ status: "STALE" });
      return true;
    } finally {
      setEditBusy(false);
    }
  };
  const amendConfigurationIntent = async (
    previous: ConfigurationIntent | ApplicationIntent,
    replacement: ConfigurationIntent | ApplicationIntent | null,
  ): Promise<boolean> => {
    const index = intents.indexOf(previous);
    if (!sessionId || index < 0) {
      setEditError({
        code: "EDIT_COMMAND_CONFLICT",
        message:
          "Черновик изменился. Повторите действие после обновления страницы.",
      });
      return false;
    }
    setEditBusy(true);
    try {
      const amend = isApplicationIntent(previous)
        ? api.amendApplicationLibraryDraft
        : api.amendServiceConfigurationDraft;
      if (!amend) {
        setEditError({
          code: "EDIT_OPERATION_NOT_AVAILABLE",
          message: "Редактирование библиотек недоступно в этом backend.",
        });
        return false;
      }
      const next = await amend(sessionId, index, previous, replacement);
      if (replacement === null && next.status === "DISCARDED" && !next.error) {
        clearDraft();
        endpointPreviewRequest.current += 1;
        setEndpointPreview({ status: "STALE" });
        setVerifiedPKI({ status: "STALE" });
        return true;
      }
      if (next.error || !next.session) {
        setEditError(
          next.error || {
            code: "EDIT_COMMAND_BLOCKED",
            message: "Не удалось обновить изменение в черновике.",
          },
        );
        return false;
      }
      setEdit(next);
      setEditError(null);
      setCommandCount(next.session.commandCount);
      setIntents((current) => {
        const updated = [...current];
        if (replacement === null) updated.splice(index, 1);
        else updated[index] = replacement;
        return updated;
      });
      endpointPreviewRequest.current += 1;
      setEndpointPreview({ status: "STALE" });
      setVerifiedPKI({ status: "STALE" });
      return true;
    } finally {
      setEditBusy(false);
    }
  };
  const [importReview, setImportReview] = useState(false);
  const [importCompleted, setImportCompleted] = useState(false);
  const reviewPackage = async (
    source: string,
    kind: string,
    name: string,
    version: string,
    digest: string,
  ) => {
    setImportCompleted(false);
    if (sessionId || !api.reviewApplicationPackageImport) {
      setEditError({
        code: "EDIT_SESSION_ACTIVE",
        message: "Сначала сохраните или отмените текущий черновик.",
      });
      return false;
    }
    setEditBusy(true);
    try {
      const started = await api.startEditSession();
      if (!started.session) {
        setEditError(started.error ?? null);
        return false;
      }
      const id = started.session.sessionId;
      setSessionId(id);
      setEdit(started);
      const next = await api.reviewApplicationPackageImport(
        id,
        source,
        kind,
        name,
        version,
        digest,
      );
      if (next.status === "NO_CHANGE") {
        await api.discardEditSession(id);
        clearDraft();
        setImportCompleted(true);
        return true;
      }
      setEdit(next);
      setEditError(next.error ?? null);
      setImportReview(true);
      setReviewOpen(true);
      return !!next.plan?.saveAllowed;
    } catch {
      setEditError({
        code: "APPLICATION_PACKAGE_INVALID",
        message: "Не удалось подготовить импорт пакета.",
      });
      return false;
    } finally {
      setEditBusy(false);
    }
  };
  const review = async () => {
    if (applicationFormDirty) {
      setEditError({
        code: "LOCAL_FORM_UNSAVED",
        message:
          "Добавьте незавершённый ввод приложения в черновик или отбросьте его перед Review.",
      });
      return;
    }
    if (importReview && edit?.plan) {
      setReviewOpen(true);
      return;
    }
    if (!sessionId || commandCount === 0) {
      setReviewOpen(true);
      setEditError({
        code: "EDIT_SESSION_EMPTY",
        message: "В черновике нет изменений для проверки.",
      });
      return;
    }
    setEditBusy(true);
    setReviewOpen(true);
    setEditError(null);
    try {
      const next = await api.reviewEditSession(sessionId);
      setEdit(next);
      setEditError(next.error || null);
    } catch {
      setEditError({
        code: "EDIT_REVIEW_UNAVAILABLE",
        message: "Не удалось повторно проверить черновик. Попробуйте ещё раз.",
      });
    } finally {
      setEditBusy(false);
    }
  };
  const save = async () => {
    const planId = edit?.plan?.planId;
    if (!sessionId || !planId) return;
    setEditBusy(true);
    try {
      const next = await api.commitEditPlan(sessionId, planId);
      if (next.error) {
        setEdit(next);
        setEditError(next.error);
        return;
      }
      if (next.status === "COMMITTED") {
        if (next.current) setResult(next.current);
        setInstallationState(undefined);
        setEndpointPreview(undefined);
        setVerifiedPKI(undefined);
        clearDraft();
        if (importReview) setImportCompleted(true);
        return;
      }
      if (next.status === "COMMITTED_REFRESH_FAILED") {
        const rootToRefresh = next.current?.root || result.root || "";
        setResult({
          ...(next.current || result),
          snapshot: undefined,
          managed: undefined,
        } as OpenResult);
        setInstallationState(undefined);
        clearDraft();
        resetTopologySelection();
        setRefreshRequired(true);
        setRefreshRoot(rootToRefresh);
        setRefreshError("");
        return;
      }
      setEdit(next);
      setEditError(
        next.commit?.finding
          ? {
              code: next.commit.finding.code,
              message: next.commit.finding.safeMessage,
            }
          : {
              code: "WRITE_FAILED",
              message: "Сохранение изменений заблокировано.",
            },
      );
    } finally {
      setEditBusy(false);
    }
  };
  const refreshCommittedProject = async () => {
    if (!refreshRoot) return;
    setEditBusy(true);
    setRefreshError("");
    try {
      const next = await api.openProject(refreshRoot);
      if (
        next.status === "OPEN" &&
        (next.classification === "EMPTY_MANAGED_PROJECT" || !!next.managed)
      ) {
        setResult(next);
        clearRefreshFailure();
        return;
      }
      setRefreshError(
        next.error?.message || "Текущее представление проекта не обновлено.",
      );
    } catch {
      setRefreshError("Текущее представление проекта не обновлено.");
    } finally {
      setEditBusy(false);
    }
  };
  const discard = async () => {
    if (!sessionId) return;
    setEditBusy(true);
    try {
      await api.discardEditSession(sessionId);
      clearDraft();
      endpointPreviewRequest.current += 1;
      setEndpointPreview({ status: "STALE" });
      setVerifiedPKI({ status: "STALE" });
    } finally {
      setEditBusy(false);
    }
  };
  const applyProjectVerification = async (
    next: VerificationStatus,
    requestToken: number,
    binding: string,
    allowPreparedRuntime = false,
  ) => {
    const current = () =>
      requestToken === endpointPreviewRequest.current &&
      binding === informationBindingRef.current &&
      (verificationRuntimeRef.current === executionNode?.runtimeDigest ||
        (allowPreparedRuntime &&
          !!next.runtime?.bundleDigest &&
          verificationRuntimeRef.current === next.runtime.bundleDigest));
    if (!current()) return;
    const { current: checkedProject, ...verification } = next;
    const snapshot = checkedProject?.snapshot;
    const hasProjection = ["VERIFIED", "INVALID"].includes(verification.status);
    const matchingProjection =
      !!snapshot &&
      snapshot.projectRevision === verification.projectRevision &&
      (!checkedProject?.managed ||
        verification.projectRevision ===
          checkedProject.managed.projectRevision) &&
      checkedProject?.root === result.root &&
      checkedProject?.project?.id === result.project?.id &&
      (allowPreparedRuntime ||
        !verification.runtime?.bundleDigest ||
        !executionNode?.runtimeDigest ||
        verification.runtime.bundleDigest === executionNode.runtimeDigest) &&
      (!verification.executionNodeId ||
        !executionNode?.selectedHostId ||
        verification.executionNodeId === executionNode.selectedHostId);
    setResult((previous) => {
      if (
        !current() ||
        previous.root !== result.root ||
        previous.project?.id !== result.project?.id ||
        previous.managed?.projectRevision !== result.managed?.projectRevision
      )
        return previous;
      return {
        ...previous,
        ...(hasProjection && matchingProjection ? checkedProject : {}),
        snapshot: hasProjection && matchingProjection ? snapshot : undefined,
        verification:
          verification.status === "VERIFIED" && !matchingProjection
            ? {
                status: "UNAVAILABLE",
                error: {
                  code: "PROJECT_VERIFICATION_SNAPSHOT_UNAVAILABLE",
                  message:
                    "Результат проверки не содержит актуального снимка проекта. Повторите проверку.",
                },
              }
            : verification,
      } as OpenResult;
    });
    if (!hasProjection || !matchingProjection) return;
    if (api.getEndpointPreview) {
      const preview = await api.getEndpointPreview().catch(() => undefined);
      if (!current()) return;
      setEndpointPreview(preview);
    }
    if (api.getVerifiedPKIView) {
      const view = await api.getVerifiedPKIView().catch(() => undefined);
      if (!current()) return;
      setVerifiedPKI(view);
    }
  };
  const verify = async () => {
    if (!api.verifyProject) return;
    const requestToken = ++endpointPreviewRequest.current;
    const binding = informationBindingRef.current;
    setEditBusy(true);
    // Do not let a previously loaded PKI projection mask the result of this
    // verification attempt or keep old identity/SAN evidence visible.
    setVerifiedPKI(undefined);
    setEndpointPreview(undefined);
    setResult(
      (current) =>
        ({ ...current, verification: { status: "VERIFYING" } }) as OpenResult,
    );
    try {
      const next = await api.verifyProject().catch((): VerificationStatus => ({
        status: "UNVERIFIED",
        error: {
          code: "PROJECT_VERIFY_FAILED",
          message: "Не удалось выполнить проверку проекта.",
        },
      }));
      await applyProjectVerification(next, requestToken, binding);
    } finally {
      setEditBusy(false);
    }
  };
  const setSessionCredential = async (input: SessionCredentialInput) => {
    if (!api.setSessionCredential)
      throw new Error("SESSION_CREDENTIAL_UNAVAILABLE");
    const status = await api.setSessionCredential(input);
    setCredentialStatus(status);
    if (api.getExecutionNodeContext)
      setExecutionNode(await api.getExecutionNodeContext());
    setResult(
      (current) =>
        ({ ...current, verification: { status: "UNVERIFIED" } }) as OpenResult,
    );
    return status;
  };
  const clearSessionCredential = async () => {
    if (!api.clearSessionCredential)
      throw new Error("SESSION_CREDENTIAL_UNAVAILABLE");
    const status = await api.clearSessionCredential();
    setCredentialStatus(status);
    if (api.getExecutionNodeContext)
      setExecutionNode(await api.getExecutionNodeContext());
    setResult(
      (current) =>
        ({ ...current, verification: { status: "UNVERIFIED" } }) as OpenResult,
    );
    return status;
  };
  const setPKIStorePassword = async (value: string) => {
    if (!api.setPKIStorePassword)
      throw new Error("PKI_STORE_PASSWORD_UNAVAILABLE");
    const status = await api.setPKIStorePassword(value);
    setCredentialStatus(status);
    return status;
  };
  const getPendingRuntimeSecretDescriptors = async (
    serviceDeployment: string,
  ) => {
    if (!api.getPendingRuntimeSecretDescriptors)
      throw new Error("RUNTIME_SECRET_DESCRIPTORS_UNAVAILABLE");
    return api.getPendingRuntimeSecretDescriptors(serviceDeployment);
  };
  const setPendingDeploymentRuntimeSecretValues = async (
    input: Parameters<
      NonNullable<ProjectBackend["setPendingDeploymentRuntimeSecretValues"]>
    >[0],
  ) => {
    if (!api.setPendingDeploymentRuntimeSecretValues)
      throw new Error("RUNTIME_SECRET_DESCRIPTORS_UNAVAILABLE");
    await api.setPendingDeploymentRuntimeSecretValues(input);
  };

  const choosePendingDeploymentRuntimeSecretFile = async (
    input: Parameters<
      NonNullable<ProjectBackend["choosePendingDeploymentRuntimeSecretFile"]>
    >[0],
  ) => {
    if (!api.choosePendingDeploymentRuntimeSecretFile)
      throw new Error("SECRET_FILE_IMPORT_UNAVAILABLE");
    return api.choosePendingDeploymentRuntimeSecretFile(input);
  };
  const selectExecutionNode = async (hostId: string) => {
    if (!api.selectExecutionNode)
      throw new Error("EXECUTION_NODE_SELECTION_UNAVAILABLE");
    const context = await api.selectExecutionNode(hostId);
    setExecutionNode(context);
    endpointPreviewRequest.current += 1;
    setEndpointPreview({ status: "STALE" });
    setVerifiedPKI({ status: "STALE" });
    return context;
  };
  const checkExecutionNode = async (): Promise<ExecutionNodeReadiness> => {
    if (!api.checkExecutionNode)
      throw new Error("EXECUTION_NODE_CHECK_UNAVAILABLE");
    const binding = informationBindingRef.current;
    setNodePreparation(null);
    const readiness = await api.checkExecutionNode();
    const refreshed = await api
      .getExecutionNodeContext?.()
      .catch(() => undefined);
    if (binding !== informationBindingRef.current)
      throw new Error("SERVER_INFORMATION_BINDING_CHANGED");
    setExecutionNode((current) =>
      current
        ? {
            ...(refreshed || current),
            status: readiness.status,
            runtimeDigest: refreshed?.runtimeDigest,
          }
        : current,
    );
    if (readiness.status === "READY" && (showVaultStatus || !coreProjectionReady || serviceConfigurationPreviewError)) {
      if (showVaultStatus || serviceConfigurationPreviewError)
        servicePreviewRequests.current.clear();
      setServicePreviewAttempt((value) => value + 1);
    }
    setLastNodeCheck({
      binding: nodeCheckBinding(refreshed || executionNode),
      readiness,
    });
    return readiness;
  };
  const probeExecutionNodeHostKey = async (): Promise<HostKeyProbeResult> => {
    if (!api.probeExecutionNodeHostKey)
      throw new Error("EXECUTION_NODE_HOST_KEY_PROBE_UNAVAILABLE");
    return api.probeExecutionNodeHostKey();
  };
  const approveExecutionNodeHostKey = async (
    probeId: string,
  ): Promise<HostKeyProbeResult> => {
    if (!api.approveExecutionNodeHostKey)
      throw new Error("EXECUTION_NODE_HOST_KEY_APPROVAL_UNAVAILABLE");
    const result = await api.approveExecutionNodeHostKey(probeId);
    if (result.status === "APPROVED" && api.getExecutionNodeContext)
      setExecutionNode(await api.getExecutionNodeContext());
    return result;
  };
  const declineExecutionNodeHostKey = async (): Promise<HostKeyProbeResult> => {
    if (!api.declineExecutionNodeHostKey)
      throw new Error("EXECUTION_NODE_HOST_KEY_APPROVAL_UNAVAILABLE");
    const result = await api.declineExecutionNodeHostKey();
    if (api.getExecutionNodeContext)
      setExecutionNode(await api.getExecutionNodeContext());
    return result;
  };
  const probeTargetHostKey = async (
    hostId: string,
  ): Promise<HostKeyProbeResult> => {
    if (!api.probeTargetHostKey)
      throw new Error("TARGET_HOST_KEY_PROBE_UNAVAILABLE");
    return api.probeTargetHostKey(hostId);
  };
  const approveTargetHostKey = async (
    probeId: string,
  ): Promise<HostKeyProbeResult> => {
    if (!api.approveTargetHostKey)
      throw new Error("TARGET_HOST_KEY_APPROVAL_UNAVAILABLE");
    return api.approveTargetHostKey(probeId);
  };
  const declineTargetHostKey = async (): Promise<HostKeyProbeResult> => {
    if (!api.declineTargetHostKey)
      throw new Error("TARGET_HOST_KEY_APPROVAL_UNAVAILABLE");
    return api.declineTargetHostKey();
  };
  const planExecutionNodePreparation =
    async (): Promise<ExecutionNodePreparation> => {
      if (!api.planExecutionNodePreparation)
        throw new Error("EXECUTION_NODE_PREPARATION_UNAVAILABLE");
      const binding = informationBindingRef.current;
      let preparation: ExecutionNodePreparation;
      try {
        preparation = await api.planExecutionNodePreparation();
      } catch (error) {
        setNodePreparation({ binding, value: { status: "BLOCKED", error: { code: "EXECUTION_NODE_PREPARATION_UNAVAILABLE", message: "Не удалось спланировать подготовку узла." } } });
        throw error;
      }
      const refreshed = await api.getExecutionNodeContext?.().catch(() => undefined);
      if (binding !== informationBindingRef.current)
        throw new Error("SERVER_INFORMATION_BINDING_CHANGED");
      if (refreshed) setExecutionNode(refreshed);
      setNodePreparation({ binding, value: preparation });
      return preparation;
    };
  const prepareExecutionNode = async (
    planId: string,
  ): Promise<ExecutionNodePreparation> => {
    if (!api.prepareExecutionNode)
      throw new Error("EXECUTION_NODE_PREPARATION_UNAVAILABLE");
    const binding = informationBindingRef.current;
    const requestToken = ++endpointPreviewRequest.current;
    setVerifiedPKI(undefined);
    setEndpointPreview(undefined);
    setNodePreparation({ binding, value: { status: "PREPARING", planId } });
    let preparation: ExecutionNodePreparation;
    const unsubscribe = api.subscribePreparationProgress?.((progress) => {
      if (progress.planId !== planId) return;
      setNodePreparation((current) =>
        current?.binding === binding && current.value.status === "PREPARING" && current.value.planId === planId
          ? { ...current, progress } : current,
      );
    });
    try {
      preparation = await api.prepareExecutionNode(planId);
    } catch (error) {
      setNodePreparation({ binding, value: { status: "BLOCKED", error: { code: "EXECUTION_NODE_PREPARATION_UNAVAILABLE", message: "Не удалось выполнить подготовку узла." } } });
      throw error;
    } finally {
      unsubscribe?.();
    }
    if (binding !== informationBindingRef.current)
      throw new Error("SERVER_INFORMATION_BINDING_CHANGED");
    setNodePreparation({ binding, value: preparation });
    if (preparation.verification) {
      await applyProjectVerification(preparation.verification, requestToken, binding, true);
    }
    if (binding !== informationBindingRef.current || requestToken !== endpointPreviewRequest.current)
      throw new Error("SERVER_INFORMATION_BINDING_CHANGED");
    if (preparation.status === "PREPARED") {
      await checkExecutionNode();
    } else {
      const refreshed = await api
        .getExecutionNodeContext?.()
        .catch(() => undefined);
      setExecutionNode((current) =>
        current
          ? {
              ...(refreshed || current),
              status: preparation.status,
              runtimeDigest: refreshed?.runtimeDigest,
            }
          : current,
      );
    }
    return preparation;
  };

  return (
    <div className="shell">
      <div className="sidebar-brand" title="Транснефть · Установщик платформы ЭВОСКАДА">
          <picture>
            <source media="(max-width: 1050px)" srcSet="./transneft-symbol.svg" />
            <img src="./transneft.svg" alt="Транснефть" />
          </picture>
          <span className="product-name">Установщик платформы ЭВОСКАДА</span>
          <span className="product-short" aria-hidden="true">ЭВО</span>
        </div>
      <aside className="app-sidebar">
        <nav aria-label="Основная навигация">
          {navigation
            .filter((item) =>
              [
                "project",
                "servers",
                "topology",
                "certificates",
                "services",
                "applications",
                "installation",
                "logs",
                "help",
                "about",
                "settings",
              ].includes(item.id),
            )
            .map((item) => {
              const enabled =
                (!["services", "applications", "installation"].includes(
                  item.id,
                ) ||
                  corePagesAvailable) &&
                (item.id === "project" ||
                  (item.id === "servers" && projectOpen) ||
                  (item.id === "topology" && topologyAvailable) ||
                  (item.id === "certificates" && topologyAvailable) ||
                  (item.id === "services" && topologyAvailable) ||
                  (item.id === "applications" && projectOpen) ||
                  (item.id === "installation" && projectOpen) ||
                  item.id === "logs" ||
                  item.id === "help" ||
                  item.id === "about" ||
                  item.id === "settings");
              return (
                <button
                  key={item.id}
                  className={
                    item.id === page ? "active" : enabled ? undefined : "future"
                  }
                  disabled={!enabled}
                  title={
                    !enabled &&
                    ["services", "applications", "installation"].includes(
                      item.id,
                    )
                      ? item.label + " · " + serviceConfigurationPreviewNotice
                      : item.label
                  }
                  aria-label={item.label}
                  aria-current={item.id === page ? "page" : undefined}
                  onClick={() => {
                    if (
                      item.id !== "project" &&
                      item.id !== "servers" &&
                      item.id !== "topology" &&
                      item.id !== "certificates" &&
                      item.id !== "services" &&
                      item.id !== "applications" &&
                      item.id !== "installation" &&
                      item.id !== "logs" &&
                      item.id !== "help" &&
                      item.id !== "about" &&
                      item.id !== "settings"
                    )
                      return;
                    if (
                      page === "applications" &&
                      applicationFormDirty &&
                      !window.confirm(
                        "Отбросить несохранённый ввод формы приложения?",
                      )
                    )
                      return;
                    setApplicationFormDirty(false);
                    setPage(item.id as Page);
                    if (item.id === "services") setServicesView("list");
                  }}
                >
                  <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
                    <path d={item.icon} />
                  </svg>
                  <span>{item.label}</span>
                </button>
              );
            })}
        </nav>
      </aside>
      <header className="app-header">
          <div className="app-project-identity">
            <strong>{title}</strong>
            <span>
              {result.root || "Выберите существующий проект или создайте новый"}
            </span>
          </div>
          <div className="app-header-statuses">
            {showVaultStatus && (
              <span
                role="status"
                className={`status-chip status-chip--${vaultStatus === "CONNECTED" ? "success" : vaultStatus === "ERROR" ? "danger" : "neutral"}`}
                title="Доступность Vault с машины Installer"
              >
                Vault · {vaultStatus === "CONNECTED" ? "Подключен" : vaultStatus === "ERROR" ? "Ошибка" : "Не известно"}
              </span>
            )}
            {projectOpen && (
              <div className={sessionId ? "unsaved" : "readonly"}>
                {sessionId ? "Есть несохранённые изменения" : "Сохранено"}
              </div>
            )}
            {projectOpen &&
              (verification.error || verification.status === "INVALID" || verificationWarnings ? (
                <button
                  className={`status-chip status-chip--${verification.error || verification.status === "INVALID" ? "danger" : "warning"}`}
                  type="button"
                  onClick={() => requestPage("project")}
                  title={verification.error
                    ? verificationErrorMessage(verification.error.code)
                    : "Открыть замечания проверки проекта"}
                >
                  {verificationLabel(verification.status, !!verification.error, verificationWarnings)}
                </button>
              ) : (
                <div className="readonly">
                  {verificationLabel(verification.status)}
                </div>
              ))}
          </div>
          {projectOpen && (
            <button
              className={`execution-node-badge status-chip--${nodeDisplayStatus.tone}`}
              aria-label="Открыть узел выполнения"
              onClick={() => requestPage("servers")}
              title="Открыть узел выполнения на странице «Серверы»"
            >
              Узел выполнения:{" "}
              {nodeDisplayStatus.label.replace(/^Проверен: /, "")}
              {executionNode?.safeLabel
                ? ` · ${executionNode.safeLabel.split(" · ")[0]}`
                : ""}
            </button>
          )}
          {projectOpen && (
            <button
              type="button"
              className={`installation-global-status ${installationView.tone}`}
              disabled={!corePagesAvailable}
              onClick={() => {
                if (page === "applications" && !confirmApplicationExit())
                  return;
                setPage("installation");
                setInstallationTab(
                  installationView.stage === "result"
                    ? "result"
                    : installationView.stage === "execution"
                      ? "execution"
                      : "summary",
                );
              }}
              aria-label={`Открыть установку: ${installationView.label}${installationView.percent === undefined ? "" : `, ${installationView.percent}%`}`}
            >
              <strong>
                {installationView.label}
                {installationView.percent === undefined
                  ? ""
                  : ` · ${installationView.percent}%`}
              </strong>
              <small>{installationView.detail}</small>
            </button>
          )}
          <div className="app-header-actions">
            <button
              className="outline"
              onClick={() => setProjectDialog(true)}
              disabled={loading || creating || !!sessionId || refreshRequired}
            >
              Создать проект
            </button>
            <button
              className="outline"
              onClick={open}
              disabled={loading || creating || !!sessionId || refreshRequired}
            >
              Открыть проект
            </button>
            {sessionId && commandCount > 0 && (
              <button onClick={review} disabled={editBusy}>
                Сохранить
              </button>
            )}
            {projectOpen && (
              <button
                className={
                  projectVerificationIsNext ? "outline next-step-hint" : "outline"
                }
                onClick={verify}
                disabled={
                  editBusy ||
                  refreshRequired ||
                  verification.status === "VERIFYING"
                }
              >
                Проверить
              </button>
            )}
            {api.exitApplication && (
              <button
                className="outline"
                type="button"
                disabled={hostExitStatus !== ""}
                onClick={() => {
                  void api.exitApplication!()
                    .then((exit) => {
                      setHostExitStatus(
                        exit.status === "EXIT_AFTER_RUN"
                          ? "Приложение завершит работу после текущего выполнения."
                          : "Приложение завершает работу.",
                      );
                    })
                    .catch(() =>
                      setHostExitStatus("Не удалось завершить приложение."),
                    );
                }}
              >
                Выйти
              </button>
            )}
            {hostExitStatus && (
              <span role="status" aria-live="polite">
                {hostExitStatus}
              </span>
            )}
          </div>
      </header>
      <main className="app-main">
        <div className="workspace-content">
          {!loading && !creating && corePagesAvailable && !coreProjectionReady &&
            ["services", "applications", "installation"].includes(page) && (
              <section className="card topology-warning" role="status">
                {serviceConfigurationPreviewNotice}
              </section>
            )}
          {refreshRequired && (
            <section className="card refresh-required" role="alert">
              <h2>Проект сохранён, но текущее представление не обновлено</h2>
              <p>
                Канонические файлы уже записаны. Повторное сохранение
                недоступно, пока проект не будет безопасно перечитан.
              </p>
              {refreshError && <p className="field-error">{refreshError}</p>}
              <button
                onClick={refreshCommittedProject}
                disabled={editBusy || !refreshRoot}
              >
                Обновить проект
              </button>
            </section>
          )}
          {(loading || creating) && (
            <section className="card">
              {creating ? "Безопасное создание проекта…" : "Открытие проекта…"}
            </section>
          )}
          {!loading &&
            !creating &&
            result.status === "NO_PROJECT" &&
            page === "project" && (
              <section className="empty card">
                <h1>Создайте или откройте проект</h1>
                <p>
                  Новый проект содержит только метаданные и закреплённые версии
                  из проверенного локального пакета.
                </p>
                <button onClick={() => setProjectDialog(true)}>
                  Создать проект
                </button>
                <button className="outline" onClick={open}>
                  Открыть папку проекта
                </button>
              </section>
            )}
          {!loading &&
            !creating &&
            result.status === "ERROR" &&
            page === "project" && (
              <section className="error card">
                <h1>Проект не открыт</h1>
                <p>{result.error?.message}</p>
                <code>{result.error?.code}</code>
                <button onClick={() => setProjectDialog(true)}>
                  Создать проект
                </button>
                <button className="outline" onClick={open}>
                  Открыть другой проект
                </button>
              </section>
            )}
          {!loading && !creating && projectOpen && page === "project" && (
            <ProjectPage
              empty={!!empty}
              snapshot={snapshot}
              managed={managed}
              catalogStatus={result.catalog?.status}
              verification={verification}
              local={local}
              onClose={close}
              onServers={() => setPage("servers")}
              closeDisabled={!!sessionId || refreshRequired}
              exportAvailable={
                !sessionId &&
                !refreshRequired &&
                !!api.planProjectExport &&
                !!api.commitProjectExport
              }
              onExport={openExport}
              bundleUpdate={bundleUpdate}
              bundleBusy={bundleBusy}
              onRefreshBundle={refreshBundleUpdate}
              onConfirmBundle={confirmBundleUpdate}
            />
          )}
          {!loading && !creating && projectOpen && page === "servers" && (
            <ServersPage
              snapshot={snapshot}
              managed={managed}
              empty={!!empty}
              intents={intents.filter(
                (intent): intent is ServerIntent =>
                  intent.operation === "CreateServer" ||
                  intent.operation === "UpdateServer" ||
                  intent.operation === "DeleteServer",
              )}
              serverTypes={serverTypes}
              configError={configError}
              busy={editBusy || currentPreparation?.status === "PREPARING"}
              structuralDisabled={refreshRequired}
              onAppend={appendStructuralIntent}
              onReview={review}
              onDiscard={discard}
              commandCount={commandCount}
              credentialStatus={credentialStatus}
              onSetCredential={setSessionCredential}
              onClearCredential={clearSessionCredential}
              serverInformation={serverInformation}
              onProbeServerInformation={
                api.probeServerInformation ? probeServerInformation : undefined
              }
              onCheckServerInformation={
                api.checkServerInformation ? checkServerInformation : undefined
              }
              cachedNodeReadiness={
                lastNodeCheck?.binding === nodeCheckBinding(executionNode)
                  ? lastNodeCheck.readiness
                  : null
              }
              executionNode={executionNode}
              nodeDisplayStatus={nodeDisplayStatus}
              coreProjectionNotice={
                !coreProjectionReady
                  ? serviceConfigurationPreviewNotice
                  : undefined
              }
              onSelectExecutionNode={selectExecutionNode}
              onCheckExecutionNode={checkExecutionNode}
              onProbeExecutionNodeHostKey={probeExecutionNodeHostKey}
              onApproveExecutionNodeHostKey={approveExecutionNodeHostKey}
              onDeclineExecutionNodeHostKey={declineExecutionNodeHostKey}
              onProbeTargetHostKey={probeTargetHostKey}
              onApproveTargetHostKey={approveTargetHostKey}
              onDeclineTargetHostKey={declineTargetHostKey}
              onPlanExecutionNodePreparation={planExecutionNodePreparation}
              runRecoveryPanel={
                <>
                  <button
                    className="outline"
                    onClick={inspectOrphanRun}
                    disabled={bundleBusy}
                  >
                    Проверить прежний запуск
                  </button>
                  {orphanRun?.runId && (
                    <div className="row" role="status">
                      <span>Запуск: {orphanRun.runId}</span>
                      {orphanRun.projectRevision && (
                        <span>Ревизия: {orphanRun.projectRevision}</span>
                      )}
                      <span>{orphanRun.runState}</span>
                      {["FOUND", "CURRENT"].includes(orphanRun.status) &&
                        !orphanRun.vaultRecoveryPasswordRequired && (
                        <button
                          className="outline"
                          disabled={bundleBusy}
                          onClick={attachOrphanRun}
                        >
                          {orphanRun.status === "CURRENT"
                            ? "Открыть выполнение"
                            : "Подключиться"}
                        </button>
                      )}
                    </div>
                  )}
                  {orphanRun?.vaultRecoveryPasswordRequired && (
                    <form
                      onSubmit={async (event) => {
                        event.preventDefault();
                        const form = event.currentTarget;
                        const password = String(new FormData(form).get("recoveryPassword") ?? "");
                        form.reset();
                        try {
                          await setOutputEncryptionPassword(password, password);
                          await attachOrphanRun();
                        } catch {
                          setOrphanRun((current) => current && {
                            ...current,
                            error: {
                              code: "VAULT_APPLY_RECOVERY_PASSWORD_REQUIRED",
                              message: "Введите исходный пароль шифрования этого запуска.",
                            },
                          });
                        }
                      }}
                    >
                      <label>
                        Пароль шифрования запуска
                        <input name="recoveryPassword" type="password" autoComplete="current-password" required />
                      </label>
                      <button className="outline" type="submit" disabled={bundleBusy}>
                        Подключиться
                      </button>
                    </form>
                  )}
                  {orphanRun?.status === "CURRENT" && (
                    <p role="status">
                      Запуск уже известен этому Installer. Откройте выполнение,
                      чтобы восстановить наблюдение.
                    </p>
                  )}
                  {orphanRun?.status === "NONE" && (
                    <p role="status">Прежний активный запуск не найден.</p>
                  )}
                  {orphanRun?.status === "UNAVAILABLE" && (
                    <p role="status">
                      Запуск недоступен. Проверьте SSH-доступ и исходный узел
                      исполнения.
                    </p>
                  )}
                  {orphanRun?.status === "UNKNOWN" && (
                    <p role="status">
                      Состояние прежнего запуска не подтверждено.
                    </p>
                  )}
                  {orphanRun?.error && (
                    <p role="alert">{orphanRun.error.message}</p>
                  )}
                </>
              }
              onPrepareExecutionNode={prepareExecutionNode}
            />
          )}
          {!loading && !creating && projectOpen && page === "topology" && (
            <TopologyPage
              managed={managed}
              catalog={result.catalog}
              intents={intents.filter(
                (
                  intent,
                ): intent is
                  | DeploymentIntent
                  | PlacementIntent
                  | EndpointIntent
                  | ProviderIntent =>
                  intent.operation === "CreateServiceDeployment" ||
                  intent.operation === "DeleteServiceDeployment" ||
                  intent.operation === "ReconcileDeploymentPlacement" ||
                  intent.operation ===
                    "ReconcileHostScopedDeploymentPlacement" ||
                  intent.operation === "CreateEndpointGroup" ||
                  intent.operation === "UpdateEndpointGroup" ||
                  intent.operation === "DeleteEndpointGroup" ||
                  intent.operation === "SetServiceEndpointGroup" ||
                  intent.operation === "ClearServiceEndpointGroup" ||
                  intent.operation === "ReconcileEndpointProvider" ||
                  intent.operation === "ClearEndpointProvider",
              )}
              serverIntents={intents.filter(
                (intent): intent is ServerIntent =>
                  intent.operation === "CreateServer" ||
                  intent.operation === "UpdateServer" ||
                  intent.operation === "DeleteServer",
              )}
              busy={editBusy}
              structuralDisabled={refreshRequired}
              commandCount={commandCount}
              onAppend={appendStructuralIntent}
              onReview={review}
              onDiscard={discard}
              activeTab={topologyTab}
              onActiveTabChange={setTopologyTab}
              selectedDeploymentId={selectedTopologyDeployment}
              onSelectedDeploymentChange={setSelectedTopologyDeployment}
              selectedHostId={selectedTopologyHost}
              onSelectedHostChange={setSelectedTopologyHost}
              onConfigureDeployment={(deploymentId) => {
                setSelectedTopologyDeployment(deploymentId);
                setSelectedServiceDeployment(deploymentId);
                setSelectedServiceMember("");
                setFocusServiceMemberSettings(false);
                setServicesView("detail");
                setPage("services");
              }}
              onConfigureMember={(deploymentId, memberId) => {
                setSelectedTopologyDeployment(deploymentId);
                setSelectedServiceDeployment(deploymentId);
                setSelectedServiceMember(memberId);
                setFocusServiceMemberSettings(true);
                setServicesView("detail");
                setPage("services");
              }}
              preview={endpointPreview}
              verificationStatus={verification.status}
            />
          )}
          {!loading &&
            !creating &&
            projectOpen &&
            corePagesAvailable &&
            page === "applications" && (
              <ApplicationsPage
                managed={managed}
                snapshot={snapshot}
                intents={intents.filter(isApplicationIntent)}
                busy={
                  editBusy ||
                  refreshRequired ||
                  ["STARTING", "RUNNING", "CANCELLING"].includes(
                    installationRun?.run?.state || "",
                  )
                }
                onAppend={appendStructuralIntent}
                onAmend={amendConfigurationIntent}
                onReview={review}
                onInstallation={() => setPage("installation")}
                onProviderSecrets={(deployment) => {
                  setSelectedServiceDeployment(deployment);
                  setSelectedServiceMember("");
                  setServicesView("detail");
                  setPage("services");
                }}
                onDirtyChange={setApplicationFormDirty}
                choosePackage={api.chooseApplicationPackageDirectory}
                onImport={reviewPackage}
                draftActive={!!sessionId}
                backendError={editError?.message}
                importCompleted={importCompleted}
                loadSecrets={api.getRuntimeSecretDescriptors}
                loadPendingSecrets={api.getPendingApplicationRuntimeSecretDescriptors}
                loadSecretStatuses={api.getRuntimeSecretStatuses}
                executionContextKey={JSON.stringify([
                  executionNode?.selectionKind,
                  executionNode?.selectedHostId,
                  executionNode?.runtimeDigest,
                  executionNode?.status,
                ])}
                saveSecrets={api.setDeploymentRuntimeSecretValues}
                loadSecretAvailability={
                  api.getApplicationRuntimeSecretAvailability
                }
              />
            )}
          {!loading &&
            !creating &&
            projectOpen &&
            corePagesAvailable &&
            page === "services" && (
              <ServicesPage
                key={serviceFormEpoch}
                managed={managed}
                catalog={result.catalog}
                effectivePreview={visibleServiceConfigurationPreview}
                corePreviewNotice={serviceConfigurationPreviewNotice}
                deploymentIntents={intents.filter(
                  (intent): intent is DeploymentIntent =>
                    intent.operation === "CreateServiceDeployment" ||
                    intent.operation === "DeleteServiceDeployment",
                )}
                placementIntents={intents.filter(
                  (intent): intent is PlacementIntent =>
                    intent.operation === "ReconcileDeploymentPlacement" ||
                    intent.operation ===
                      "ReconcileHostScopedDeploymentPlacement",
                )}
                certificateIntents={intents.filter(
                  (intent): intent is CertificateIntent =>
                    intent.operation === "CreateCertificateAuthority" ||
                    intent.operation === "UpdateCertificateAuthority" ||
                    intent.operation === "DeleteCertificateAuthority" ||
                    intent.operation === "CreateCertificateProfile" ||
                    intent.operation === "UpdateCertificateProfile" ||
                    intent.operation === "DeleteCertificateProfile" ||
                    intent.operation === "CreateTLSProfile" ||
                    intent.operation === "UpdateTLSProfile" ||
                    intent.operation === "DeleteTLSProfile" ||
                    intent.operation === "CreateCertificateScope" ||
                    intent.operation === "UpdateCertificateScope" ||
                    intent.operation === "DeleteCertificateScope",
                )}
                configurationIntents={intents.filter(
                  (intent): intent is ConfigurationIntent =>
                    intent.operation === "SetServiceConfigurationValue" ||
                    intent.operation === "RemoveServiceConfigurationOverride",
                )}
                busy={editBusy}
                structuralDisabled={refreshRequired}
                commandCount={commandCount}
                error={editError?.message}
                view={servicesView}
                selectedDeploymentId={selectedServiceDeployment}
                selectedMemberId={selectedServiceMember}
                focusMemberSettings={focusServiceMemberSettings}
                onSelectedMemberChange={setSelectedServiceMember}
                onOpenDeployment={(deploymentId) => {
                  setSelectedServiceDeployment(deploymentId);
                  setSelectedServiceMember("");
                  setFocusServiceMemberSettings(false);
                  setServicesView("detail");
                }}
                onBackToList={() => {
                  setServicesView("list");
                  setSelectedServiceDeployment("");
                  setSelectedServiceMember("");
                  setFocusServiceMemberSettings(false);
                }}
                onOpenTopology={() => setPage("topology")}
                onAmend={amendConfigurationIntent}
                onManageCertificates={(memberId) => {
                  setCertificateReturn({
                    deploymentId: selectedServiceDeployment,
                    memberId,
                  });
                  setPage("certificates");
                }}
                onAppend={appendStructuralIntent}
                onReview={review}
                onDiscard={discard}
                onGetPendingRuntimeSecretDescriptors={
                  getPendingRuntimeSecretDescriptors
                }
                loadSecretStatuses={api.getRuntimeSecretStatuses}
                onSetPendingDeploymentRuntimeSecretValues={
                  setPendingDeploymentRuntimeSecretValues
                }
                onChoosePendingDeploymentRuntimeSecretFile={
                  choosePendingDeploymentRuntimeSecretFile
                }
              />
            )}
          {!loading && !creating && projectOpen && page === "certificates" && (
            <CertificatesPage
              managed={managed}
              intents={intents.filter(
                (intent): intent is CertificateIntent =>
                  intent.operation === "CreateCertificateAuthority" ||
                  intent.operation === "UpdateCertificateAuthority" ||
                  intent.operation === "DeleteCertificateAuthority" ||
                  intent.operation === "CreateCertificateProfile" ||
                  intent.operation === "UpdateCertificateProfile" ||
                  intent.operation === "DeleteCertificateProfile" ||
                  intent.operation === "CreateTLSProfile" ||
                  intent.operation === "UpdateTLSProfile" ||
                  intent.operation === "DeleteTLSProfile" ||
                  intent.operation === "CreateCertificateScope" ||
                  intent.operation === "UpdateCertificateScope" ||
                  intent.operation === "DeleteCertificateScope",
              )}
              busy={editBusy}
              structuralDisabled={refreshRequired}
              commandCount={commandCount}
              sourceOptions={certificateSources}
              backendError={editError?.message}
              verification={verification}
              verifiedPKI={verifiedPKI}
              credentialStatus={credentialStatus}
              onAppend={appendStructuralIntent}
              onSetPKIStorePassword={setPKIStorePassword}
              onReview={review}
              onDiscard={discard}
              onReturnToServices={
                certificateReturn
                  ? () => {
                      setSelectedServiceDeployment(
                        certificateReturn.deploymentId,
                      );
                      setSelectedServiceMember(
                        certificateReturn.memberId || "",
                      );
                      setServicesView("detail");
                      setPage("services");
                      setCertificateReturn(null);
                    }
                  : undefined
              }
            />
          )}
          {!loading &&
            !creating &&
            projectOpen &&
            corePagesAvailable &&
            page === "installation" && (
              <InstallationPage
                key={result.root}
                state={installationState}
                draftActive={!!sessionId || refreshRequired}
                tab={installationTab}
                onTabChange={setInstallationTab}
                onOpenServers={() => setPage("servers")}
                plan={installationPlan}
                selectedSkippedServices={installationSkippedServices}
                onSkippedServicesChange={setInstallationSkippedServices}
                selectedSkipInfrastructureVerify={installationSkipInfraVerify}
                onSkipInfrastructureVerifyChange={
                  setInstallationSkipInfraVerify
                }
                selectedExecutionMode={installationExecutionMode}
                onExecutionModeChange={setInstallationExecutionMode}
                busy={installationBusy}
                starting={installationStarting}
                onCreatePlan={createInstallationPlan}
                applicationVaultSources={installationVaultSources}
                onApplicationVaultSourcesChange={(sources) => {
                  setInstallationVaultSources(sources);
                  setInstallationPlan(undefined);
                }}
                serviceDeployments={Object.values(
                  result.managed?.deployments || {},
                ).map((item) => ({
                  deploymentId: item.deploymentId,
                  serviceType: item.serviceType,
                }))}
                serviceExecutionPriorities={serviceExecutionPriorities}
                libraryDeployments={Object.entries(
                  result.managed?.applicationLibraries || {},
                ).map(([deploymentId, value]) => ({
                  deploymentId,
                  libraryRef: value.libraryRef,
                }))}
                libraryExecutionPriorities={libraryExecutionPriorities}
                onApprovePlan={approveInstallationPlan}
                approvalErrorAttempt={approvalErrorAttempt}
                run={installationRun}
                runPlan={runPlan}
                runProgress={runProgress}
                events={installationEvents}
                credentialStatus={credentialStatus}
                onSetOutputEncryptionPassword={setOutputEncryptionPassword}
                secretOutputPackages={secretOutputPackages}
                outputDelivery={outputDelivery}
                onRefreshSecretOutputs={() => void refreshSecretOutputs()}
                onCollectSecretOutputs={() =>
                  collectAndDeliverSecretOutputs(
                    installationRun?.run?.runId || "",
                    true,
                  )
                }
                onStart={startApprovedInstallation}
                onCancel={cancelInstallationRun}
              />
            )}
          {!loading && !creating && (
            <UtilityPages
              page={page}
              managed={managed}
              projectSettingDraftValues={projectSettingValuesFromDraft(intents)}
              onAppendProjectSetting={appendStructuralIntent}
              editError={editError}
              events={installationEvents}
              runId={installationRun?.run?.runId}
              configVersion={applicationConfigVersion}
              serverTypes={serverTypes}
              configError={configError}
              onNavigate={setPage}
            />
          )}
          {projectDialog && (
            <div className="modal" role="presentation">
              <form className="card dialog" onSubmit={create}>
                <h1>Создать проект</h1>
                <label>
                  Название проекта
                  <input
                    maxLength={256}
                    value={name}
                    onChange={(event) => {
                      setName(event.target.value);
                      setNameRequired(false);
                      setCreateError(null);
                    }}
                    autoFocus
                    aria-invalid={nameRequired || !!nameError}
                  />
                </label>
                {nameRequired && (
                  <p className="field-error" role="alert">
                    Заполните «Название проекта»: оно задаёт новую папку
                    проекта.
                  </p>
                )}
                {nameError && (
                  <p className="field-error" role="alert">
                    {nameError}
                  </p>
                )}
                <label>
                  Новая папка проекта
                  <input
                    required
                    value={destination}
                    onChange={(event) => updateDestination(event.target.value)}
                    onBlur={adoptDestinationParent}
                    placeholder="C:\\Projects\\production"
                  />
                </label>
                <div className="actions">
                  <button
                    type="button"
                    className="outline"
                    onClick={chooseParent}
                  >
                    Выбрать родительскую папку
                  </button>
                  <button
                    type="button"
                    className="outline"
                    onClick={() => setProjectDialog(false)}
                  >
                    Отмена
                  </button>
                  <button
                    type="submit"
                    disabled={creating || !destination.trim()}
                  >
                    Создать проект
                  </button>
                </div>
                {createError && (
                  <p className="field-error" role="alert">
                    <code>{createError.code}</code> {createError.message}
                  </p>
                )}
                <p>
                  Название проекта всегда задаёт последнюю папку в пути. Будет
                  создан только <code>project.yml</code>.
                </p>
              </form>
            </div>
          )}
          {reviewOpen && (
            <ReviewDialog
              edit={edit}
              error={editError}
              busy={editBusy}
              onClose={() => {
                setReviewOpen(false);
                if (importReview) {
                  void discard();
                  setImportReview(false);
                }
              }}
              onReview={review}
              onSave={save}
              onDiscard={discard}
            />
          )}
          {exportDialog && (
            <ProjectExportDialog
              parent={exportParent}
              name={exportName}
              operation={exportOperation}
              busy={exportBusy}
              onParentChange={setExportParent}
              onNameChange={setExportName}
              onChooseParent={chooseExportParent}
              onPreview={previewExport}
              onCommit={commitExport}
              onReopen={reopenExport}
              onClose={() => !exportBusy && setExportDialog(false)}
            />
          )}
        </div>
      </main>
    </div>
  );
}

function ProjectPage({
  catalogStatus,
  bundleUpdate,
  bundleBusy,
  onRefreshBundle,
  onConfirmBundle,
  empty,
  snapshot,
  managed,
  verification,
  local,
  onClose,
  onServers,
  closeDisabled,
  exportAvailable,
  onExport,
}: {
  catalogStatus?: string;
  bundleUpdate: RuntimeBundleUpdate | null;
  bundleBusy: boolean;
  onRefreshBundle: () => void;
  onConfirmBundle: () => void;
  empty: boolean;
  snapshot: OpenResult["snapshot"];
  managed: OpenResult["managed"];
  verification: NonNullable<OpenResult["verification"]>;
  local: OpenResult["project"];
  onClose: () => void;
  onServers: () => void;
  closeDisabled: boolean;
  exportAvailable: boolean;
  onExport: () => void;
}) {
  const checked =
    ["VERIFIED", "INVALID"].includes(verification.status) &&
    !!verification.projectRevision &&
    verification.projectRevision === managed?.projectRevision;
  const findings = checked || verification.error ? verification.findings || [] : [];
  const bundleCard = (
    <section className="card" aria-label="Набор установки">
      <h2>Набор установки</h2>
      {catalogStatus !== "READY" && (
        <p role="status">
          Нужна перепривязка набора установки: сохранённые данные проекта
          доступны, но текущий проверенный набор не соответствует проекту или
          отсутствует. Проверка Core и новый план пока недоступны.
        </p>
      )}
      <p>
        Поместите полученный набор целиком в папку bundle внутри проекта.
        Обнаружение не меняет привязку.
      </p>
      <button
        className="outline"
        onClick={onRefreshBundle}
        disabled={bundleBusy}
      >
        Проверить новый набор
      </button>
      {bundleUpdate?.status === "NOT_FOUND" && <p>Новый набор не найден.</p>}
      {bundleUpdate?.status === "UNCHANGED" && (
        <p>Набор уже привязан к проекту.</p>
      )}
      {bundleUpdate?.status === "PREVIEW" && (
        <>
          <dl>
            <dt>Текущий digest</dt>
            <dd>{bundleUpdate.currentArtifactDigest}</dd>
            <dt>Новый digest</dt>
            <dd>{bundleUpdate.newArtifactDigest}</dd>
            <dt>Каталог</dt>
            <dd>{bundleUpdate.newCatalogDigest}</dd>
            <dt>Версия набора / Core</dt>
            <dd>
              {bundleUpdate.bundleVersion} / {bundleUpdate.coreVersion}
            </dd>
          </dl>
          <p>
            После привязки прежняя проверка и одобренный план станут
            недействительными. Перед установкой заново подготовьте узел,
            проверьте проект и создайте план.
          </p>
          <button onClick={onConfirmBundle} disabled={bundleBusy}>
            Привязать
          </button>
        </>
      )}
      {bundleUpdate?.status === "UPDATED" && (
        <p>
          Новый набор привязан. Подготовьте узел выполнения и создайте свежий
          план.
        </p>
      )}
      {bundleUpdate?.status === "BLOCKED" &&
        bundleUpdate.error?.code !== "INSTALLATION_RUN_ACTIVE" && (
          <p role="alert">
            Привязка сейчас недоступна:{" "}
            {bundleUpdate.error?.message ||
              bundleUpdate.error?.code ||
              "проверьте набор и состояние выполнения"}
            .
          </p>
        )}
      {bundleUpdate?.status === "BLOCKED" &&
        bundleUpdate.error?.code &&
        bundleUpdate.error.code !== "INSTALLATION_RUN_ACTIVE" && (
          <p className="muted">Код: {bundleUpdate.error.code}</p>
        )}
      {bundleUpdate?.error?.code === "INSTALLATION_RUN_ACTIVE" && (
        <div role="alert">
          <p>
            Прежний запуск установки не подтверждён как завершённый. Проверка
            нового набора пока недоступна.
          </p>
          <p>
            Перейдите на страницу «Серверы», восстановите доступ к узлу
            выполнения и нажмите «Проверить прежний запуск».
          </p>
          <button className="outline" onClick={onServers}>
            Перейти к серверам
          </button>
        </div>
      )}
      {bundleUpdate?.status === "PUBLISHED_NOT_BOUND" && (
        <p role="alert">
          Набор опубликован, но проект не перепривязан. Проверьте проект и
          повторите операцию.
        </p>
      )}
      {bundleUpdate?.status === "BOUND_REFRESH_REQUIRED" && (
        <p role="alert">Привязка записана, но проект нужно открыть заново.</p>
      )}
    </section>
  );
  if (empty && local)
    return (
      <>
        <section className="title">
          <div>
            <h1>Проект ещё не настроен</h1>
            <p>
              Это корректный проект только с метаданными. Добавьте серверы,
              затем проверьте и сохраните проект.
            </p>
          </div>
          <button
            className="outline"
            onClick={onClose}
            disabled={closeDisabled}
          >
            Закрыть проект
          </button>
        </section>
        <section className="grid">
          <Stat label="Серверы" value={0} />
          <Stat label="Развёртывания / Сервисы" value={0} />
          <Stat label="Выполнения" value={0} />
          <Stat label="Инвентарь" value="Не создан" />
        </section>
        <section className="card">
          <h2>Сведения проекта</h2>
          <dl>
            <dt>Название</dt>
            <dd>{local.name}</dd>
            <dt>Project ID</dt>
            <dd>{local.id}</dd>
            <dt>Источник совместимости</dt>
            <dd>{local.source?.bundleDigest}</dd>
          </dl>
          <button onClick={onServers}>Добавить первый сервер</button>
          <button
            className="outline"
            onClick={onExport}
            disabled={!exportAvailable}
          >
            Экспортировать проект
          </button>
        </section>
        {bundleCard}
      </>
    );
  return (
    <>
      <section className="title">
        <div>
          <h1>
            {(snapshot?.project as Record<string, unknown> | undefined)?.name
              ? String((snapshot?.project as Record<string, unknown>).name)
              : "Проект"}
          </h1>
          <p>Сохранённые поля проекта, управляемые инсталлером.</p>
        </div>
        <button className="outline" onClick={onClose} disabled={closeDisabled}>
          Закрыть проект
        </button>
      </section>
      <section className="grid">
        <Stat
          label="Серверы"
          value={managed ? count(managed.servers) : "Нет данных"}
        />
        <Stat
          label="Развёртывания"
          value={managed ? count(managed.deployments) : "Нет данных"}
        />
        <Stat
          label="Профили сертификатов"
          value={managed ? count(managed.pki?.profiles) : "Нет данных"}
        />
        <Stat
          label="Замечания проверки"
          value={
            checked
              ? findings.length
              : "Не проверено"
          }
        />
      </section>
      <section className="card">
        <h2>Состояние проекта</h2>
        <dl>
          <dt>Статус</dt>
          <dd>
            {verificationLabel(verification.status, !!verification.error,
              checked && !!findings.some((finding) => finding.severity === "WARNING"))}
          </dd>
          <dt>Ревизия</dt>
          <dd>{managed?.projectRevision || snapshot?.projectRevision}</dd>
        </dl>
        {verification.error && (
          <p className="field-error" role="alert">
            {verificationErrorMessage(verification.error.code)}
          </p>
        )}
        {findings.map((finding, index) => (
          <p className={finding.severity === "BLOCKED" ? "field-error" : undefined} role="status" key={`${finding.code}-${index}`}>
            [{finding.severity}] {finding.code}: {finding.summary}
            {finding.subjectId && ` (${finding.subjectKind || "Объект"}: ${finding.subjectId})`}
          </p>
        ))}
        {verification.findingsTruncated && findings.length > 0 && (
          <p role="status">Показана часть замечаний проверки.</p>
        )}
        <button onClick={onServers}>Открыть серверы</button>
        <button
          className="outline"
          onClick={onExport}
          disabled={!exportAvailable}
        >
          Экспортировать проект
        </button>
      </section>
      {bundleCard}
    </>
  );
}

function ProjectExportDialog({
  parent,
  name,
  operation,
  busy,
  onParentChange,
  onNameChange,
  onChooseParent,
  onPreview,
  onCommit,
  onReopen,
  onClose,
}: {
  parent: string;
  name: string;
  operation: ProjectExportOperationResult | null;
  busy: boolean;
  onParentChange: (value: string) => void;
  onNameChange: (value: string) => void;
  onChooseParent: () => void;
  onPreview: (event: React.FormEvent) => void;
  onCommit: () => void;
  onReopen: () => void;
  onClose: () => void;
}) {
  const plan = operation?.plan;
  const result = operation?.result;
  const canPreview = !!parent && !!name.trim() && !busy && !plan;
  return (
    <div className="modal" role="presentation">
      <form
        className="card dialog review-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="project-export-title"
        onSubmit={onPreview}
      >
        <h1 id="project-export-title">Экспорт проекта</h1>
        {!plan && !result && (
          <>
            <p>
              Будет создана новая папка с переносимой конфигурацией проекта.
              Секреты, данные выполнения, обнаруженные сведения, планы, журналы
              и результаты не экспортируются.
            </p>
            <label>
              Папка назначения
              <div className="inline-fields">
                <input
                  value={parent}
                  onChange={(event) => onParentChange(event.target.value)}
                  placeholder="C:\\Projects"
                  required
                />
                <button
                  type="button"
                  className="outline"
                  onClick={onChooseParent}
                  disabled={busy}
                >
                  Выбрать
                </button>
              </div>
            </label>
            <label>
              Имя проекта и новой папки
              <input
                value={name}
                onChange={(event) => onNameChange(event.target.value)}
                placeholder="portable-project"
                required
                maxLength={128}
              />
            </label>
          </>
        )}
        {operation?.error && (
          <p className="field-error" role="alert">
            <code>{operation.error.code}</code> {operation.error.message}
          </p>
        )}
        {plan && (
          <>
            <p>
              Проверьте состав перед публикацией. Существующая папка назначения
              никогда не будет перезаписана.
            </p>
            <dl>
              <dt>Новая папка</dt>
              <dd>{plan.destinationRoot}</dd>
              <dt>Ревизия проекта</dt>
              <dd>{plan.sourceProjectRevision}</dd>
              <dt>Файлы</dt>
              <dd>{plan.documents.length}</dd>
              <dt>Размер</dt>
              <dd>{plan.aggregateSize} байт</dd>
            </dl>
            <p className="readonly">
              Исключено:{" "}
              {plan.excludedCategories.map(exportExclusionLabel).join(", ")}
            </p>
          </>
        )}
        {result?.status === "EXPORTED" && (
          <p className="success" role="status">
            Экспорт завершён: {result.destinationRoot}
          </p>
        )}
        <footer className="dialog-actions">
          <button
            type="button"
            className="outline"
            onClick={onClose}
            disabled={busy}
          >
            {result?.status === "EXPORTED" ? "Готово" : "Отмена"}
          </button>
          {!plan && !result && (
            <button type="submit" disabled={!canPreview}>
              {busy ? "Подготовка…" : "Проверить состав"}
            </button>
          )}
          {plan && (
            <button type="button" onClick={onCommit} disabled={busy}>
              {busy ? "Экспорт…" : "Экспортировать"}
            </button>
          )}
          {result?.status === "EXPORTED" && (
            <button type="button" onClick={onReopen} disabled={busy}>
              {busy ? "Открытие…" : "Открыть экспортированный проект"}
            </button>
          )}
        </footer>
      </form>
    </div>
  );
}

function reviewFindingMessage(code: string, fallback: string): string {
  if (code === "REFERENCE_IN_USE") {
    if (
      fallback.startsWith("Нельзя удалить экземпляр:") ||
      fallback.startsWith("Нельзя удалить группу endpoint:")
    )
      return fallback;
    return "Объект используется. Сначала удалите связанные ссылки.";
  }
  if (code === "INVALID_VALUE")
    return "Значение не соответствует ограничениям каталога.";
  return fallback;
}

function ReviewDialog({
  edit,
  error,
  busy,
  onClose,
  onReview,
  onSave,
  onDiscard,
}: {
  edit: EditResult | null;
  error: EditResult["error"] | null;
  busy: boolean;
  onClose: () => void;
  onReview: () => void;
  onSave: () => void;
  onDiscard: () => void;
}) {
  const plan = edit?.plan;
  const conflict =
    error?.code === "EDIT_COMMAND_CONFLICT" ||
    plan?.finding?.code === "EDIT_COMMAND_CONFLICT";
  return (
    <div className="modal" role="presentation">
      <section
        className="card dialog review-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="review-title"
      >
        <h1 id="review-title">Изменения конфигурации</h1>
        {error && (
          <p className="field-error" role="alert">
            <code>{error.code}</code>{" "}
            {reviewFindingMessage(error.code, error.message)}
          </p>
        )}
        {plan ? (
          <>
            {plan.finding && (
              <p className="field-error" role="alert">
                <code>{plan.finding.code}</code>{" "}
                {reviewFindingMessage(
                  plan.finding.code,
                  plan.finding.safeMessage,
                )}
              </p>
            )}
            {plan.status === "NO_CHANGE" ? (
              <p role="status">
                Изменения не затрагивают файлы проекта — сохранять нечего.
                Пароль PKCS#12 хранится только в текущем сеансе и не
                записывается в проект.
              </p>
            ) : (
              <p>
                Локальная структурная проверка завершена. Документов:{" "}
                {plan.affectedDocuments?.length ?? 0}.
              </p>
            )}
            <ul>
              {plan.semanticChanges?.map((change, index) => (
                <li key={index}>{change.safeSummary}</li>
              ))}
            </ul>
            {plan.affectedDocuments && plan.affectedDocuments.length > 0 && (
              <>
                <h2>Затрагиваемые документы</h2>
                <ul>
                  {plan.affectedDocuments.map((document) => (
                    <li key={document.logicalPath}>
                      {document.logicalPath}: {document.before?.state} →{" "}
                      {document.after?.state}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </>
        ) : (
          <p>Проверка черновика ещё не вернула план.</p>
        )}
        <div className="actions">
          <button className="outline" onClick={onClose}>
            Вернуться к редактированию
          </button>
          <button className="outline" onClick={onDiscard} disabled={busy}>
            Отменить все изменения
          </button>
          {plan?.saveAllowed ? (
            <button onClick={onSave} disabled={busy}>
              Сохранить проект
            </button>
          ) : !conflict && plan?.status !== "NO_CHANGE" ? (
            <button onClick={onReview} disabled={busy}>
              {busy ? "Проверка…" : "Повторить проверку"}
            </button>
          ) : null}
        </div>
      </section>
    </div>
  );
}
function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <article className="stat">
      <span>{label}</span>
      <strong>{value}</strong>
      {value === 0 && <small>Нет данных</small>}
    </article>
  );
}
