import { secretTooLong, secretLimitMessage } from "./input-limits";
import { useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import type {
  OpenResult,
  SessionCredentialStatus,
  VerificationStatus,
  VerifiedPKIView,
} from "./backend";

export type CertificateIntent =
  | {
      operation:
        | "CreateCertificateAuthority"
        | "UpdateCertificateAuthority"
        | "CreateCertificateProfile"
        | "UpdateCertificateProfile"
        | "CreateTLSProfile"
        | "UpdateTLSProfile"
        | "CreateCertificateScope"
        | "UpdateCertificateScope";
      entityId: string;
      entity: Record<string, unknown>;
    }
  | {
      operation:
        | "DeleteCertificateAuthority"
        | "DeleteCertificateProfile"
        | "DeleteTLSProfile"
        | "DeleteCertificateScope";
      entityId: string;
    };

type PKIKind = "authority" | "profile" | "tls" | "scope";
type PKIEntity = Record<string, unknown>;
type Rows = Record<string, PKIEntity>;
export type CertificateSourceOptions = {
  hosts: string[];
  deployments: string[];
  members: Array<{ deploymentId: string; memberId: string }>;
};

const labels: Record<PKIKind, string> = {
  authority: "Управляемые центры сертификации",
  profile: "Профили сертификатов",
  tls: "Профили TLS",
  scope: "Области применения сертификатов",
};
const policyLabels: Record<string, string> = {
  includeHostDns: "DNS-имена серверов",
  includeHostIp: "IP-адреса серверов",
  includeEndpointFqdns: "FQDN точек входа",
  includeEndpointWildcard: "Wildcard-имена точек входа",
  includeEndpointVip: "Виртуальные IP точек входа",
};
const subjectLabels: Record<string, string> = {
  C: "Страна",
  ST: "Регион",
  L: "Город",
  O: "Организация",
  OU: "Подразделение",
};
const dialogTitles: Record<PKIKind, string> = {
  authority: "Центр сертификации",
  profile: "Профиль сертификата",
  tls: "Профиль TLS",
  scope: "Область применения сертификатов",
};
const dialogTabs: Record<PKIKind, string[]> = {
  authority: [],
  tls: [],
  profile: ["Основные", "Правила SAN", "Субъект"],
  scope: ["Основные", "Источники", "DNS и IP"],
};

const kindOrder: PKIKind[] = ["authority", "profile", "tls", "scope"];
const dependencyHints: Record<PKIKind, string> = {
  authority: "Используется в профилях сертификатов.",
  profile: "Ссылается на центр сертификации.",
  tls: "Использует профиль сертификата.",
  scope: "Тоже использует профиль сертификата.",
};
const operations: Record<
  PKIKind,
  {
    create: CertificateIntent["operation"];
    update: CertificateIntent["operation"];
    remove: CertificateIntent["operation"];
  }
> = {
  authority: {
    create: "CreateCertificateAuthority",
    update: "UpdateCertificateAuthority",
    remove: "DeleteCertificateAuthority",
  },
  profile: {
    create: "CreateCertificateProfile",
    update: "UpdateCertificateProfile",
    remove: "DeleteCertificateProfile",
  },
  tls: {
    create: "CreateTLSProfile",
    update: "UpdateTLSProfile",
    remove: "DeleteTLSProfile",
  },
  scope: {
    create: "CreateCertificateScope",
    update: "UpdateCertificateScope",
    remove: "DeleteCertificateScope",
  },
};

function rowsFor(
  kind: PKIKind,
  managed: OpenResult["managed"],
  intents: CertificateIntent[],
): Rows {
  const pki = managed?.pki;
  const source =
    kind === "authority"
      ? pki?.authorities
      : kind === "profile"
        ? pki?.profiles
        : kind === "tls"
          ? pki?.tlsProfiles
          : pki?.scopes;
  const rows: Rows = { ...(source || {}) };
  for (const intent of intents) {
    const operation = operations[kind];
    if (
      (intent.operation === operation.create ||
        intent.operation === operation.update) &&
      "entity" in intent
    )
      rows[intent.entityId] = intent.entity;
    if (intent.operation === operation.remove) delete rows[intent.entityId];
  }
  return rows;
}

const stringList = (value: unknown) =>
  Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
const listText = (value: unknown) => stringList(value).join(", ");
const parseList = (value: string) =>
  value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
const asRecord = (value: unknown): PKIEntity =>
  value && typeof value === "object" && !Array.isArray(value)
    ? (value as PKIEntity)
    : {};

function secretRefLabel(value: unknown) {
  return typeof value === "string" && value.startsWith("runtime:")
    ? "runtime:••••"
    : "не задана";
}

export function CertificatesPage({
  managed,
  intents,
  busy,
  structuralDisabled,
  commandCount,
  sourceOptions,
  verification,
  verifiedPKI,
  credentialStatus,
  backendError,
  onAppend,
  onSetPKIStorePassword,
  onReview,
  onDiscard,
  onReturnToServices,
}: {
  managed: OpenResult["managed"];
  intents: CertificateIntent[];
  busy: boolean;
  structuralDisabled: boolean;
  commandCount: number;
  sourceOptions: CertificateSourceOptions;
  verification?: VerificationStatus;
  verifiedPKI?: VerifiedPKIView;
  credentialStatus?: SessionCredentialStatus | null;
  backendError?: string;
  onAppend: (intent: CertificateIntent) => Promise<boolean>;
  onSetPKIStorePassword?: (value: string) => Promise<SessionCredentialStatus>;
  onReview: () => void;
  onDiscard: () => void;
  onReturnToServices?: () => void;
}) {
  const [editor, setEditor] = useState<{ kind: PKIKind; id?: string } | null>(
    null,
  );
  const [selectedKind, setSelectedKind] = useState<PKIKind>("authority");
  const blocked = busy || structuralDisabled || commandCount >= 16;
  const pkiPasswordPresent =
    credentialStatus?.pkiStorePasswordStatus === "PRESENT";
  const allRows = useMemo(
    () => ({
      authority: rowsFor("authority", managed, intents),
      profile: rowsFor("profile", managed, intents),
      tls: rowsFor("tls", managed, intents),
      scope: rowsFor("scope", managed, intents),
    }),
    [managed, intents],
  );
  const remove = async (kind: PKIKind, entityId: string) => {
    if (
      await onAppend({
        operation: operations[kind].remove as CertificateIntent["operation"],
        entityId,
      } as CertificateIntent)
    )
      setEditor(null);
  };

  return (
    <section className="certificates-page">
      <div className="title">
        <div>
          {onReturnToServices && (
            <button className="outline" onClick={onReturnToServices}>
              Вернуться к настройке сервиса
            </button>
          )}
          <h1>Сертификаты</h1>
          <p>
            Желаемые параметры сертификатов проекта. Выпуск и применение
            сертификатов выполняются отдельно.
          </p>
        </div>
        <DraftActions
          commandCount={commandCount}
          blocked={blocked}
          onReview={onReview}
          onDiscard={onDiscard}
        />
      </div>
      <section
        className="certificate-dependency-guide"
        aria-labelledby="certificate-dependency-heading"
      >
        <div>
          <h2 id="certificate-dependency-heading">
            Порядок настройки и зависимости
          </h2>
          <p>
            Сначала центр и профиль сертификата; TLS-профиль и область
            применения — независимые ветви.
          </p>
        </div>
        <div
          className="certificate-dependency-flow"
          role="img"
          aria-label="Центр сертификации ведёт к профилю сертификата; от него независимо зависят профиль TLS и область применения"
        >
          <div className="certificate-dependency-chain">
            <span>1 · Центр сертификации</span>
            <span aria-hidden="true">→</span>
            <span>2 · Профиль сертификата</span>
          </div>
          <div className="certificate-dependency-branches">
            <div>
              <span aria-hidden="true">↗</span>
              <span>3 · Профиль TLS</span>
            </div>
            <div>
              <span aria-hidden="true">↘</span>
              <span>4 · Область применения</span>
            </div>
          </div>
        </div>
      </section>
      <div className="certificate-workspace">
        <nav className="certificate-type-nav" aria-label="Разделы сертификатов">
          {kindOrder.map((kind, index) => (
            <button
              key={kind}
              type="button"
              className={`certificate-type-option${
                selectedKind === kind ? " selected" : ""
              }`}
              aria-label={labels[kind]}
              aria-current={selectedKind === kind ? "page" : undefined}
              onClick={() => setSelectedKind(kind)}
            >
              <span className="certificate-type-title">
                <span className="certificate-type-step">{index + 1}</span>
                <span>{labels[kind]}</span>
                <span className="certificate-type-count">
                  {Object.keys(allRows[kind]).length}
                </span>
              </span>
              <small>{dependencyHints[kind]}</small>
            </button>
          ))}
        </nav>
        <article
          className="card certificate-section"
          aria-labelledby="selected-certificate-section"
        >
          <div className="section-head">
            <div>
              <h2 id="selected-certificate-section">{labels[selectedKind]}</h2>
              <small>{sectionHint(selectedKind)}</small>
            </div>
            <button
              className="outline"
              disabled={blocked}
              onClick={() => setEditor({ kind: selectedKind })}
            >
              Добавить
            </button>
          </div>
          <CertificateRows
            kind={selectedKind}
            rows={allRows[selectedKind]}
            disabled={blocked}
            onEdit={(id) => setEditor({ kind: selectedKind, id })}
            onDelete={remove}
          />
          {selectedKind === "tls" && pkiPasswordPresent && (
            <p className="muted" role="status">
              Пароль PKCS#12 сохранён в текущем сеансе. В проект он не записывается.
            </p>
          )}
        </article>
      </div>
      <CertificateIdentities
        verification={verification || { status: "UNVERIFIED" }}
        view={verifiedPKI}
      />
      {editor && (
        <CertificateDialog
          key={`${editor.kind}:${editor.id || "new"}`}
          kind={editor.kind}
          entityId={editor.id}
          entity={editor.id ? allRows[editor.kind][editor.id] : undefined}
          authorityIds={Object.keys(allRows.authority).sort()}
          profileIds={Object.keys(allRows.profile).sort()}
          sourceOptions={sourceOptions}
          disabled={blocked}
          pkiPasswordPresent={pkiPasswordPresent}
          backendError={backendError}
          onSetPKIStorePassword={onSetPKIStorePassword}
          onClose={() => setEditor(null)}
          onSubmit={async (entityId, entity) => {
            const operation = editor.id
              ? operations[editor.kind].update
              : operations[editor.kind].create;
            const accepted = await onAppend({
                operation: operation as CertificateIntent["operation"],
                entityId,
                entity,
              } as CertificateIntent);
            if (accepted) setEditor(null);
            return accepted;
          }}
        />
      )}
    </section>
  );
}

function CertificateIdentities({
  verification,
  view,
}: {
  verification: VerificationStatus;
  view?: VerifiedPKIView;
}) {
  if (verification.status !== "VERIFIED" || view?.status !== "CURRENT") return null;
  return (
    <article className="card certificate-verification">
      <div className="section-head">
        <div>
          <h2>Имена сертификатов и SAN</h2>
          <small>
            Имена и SAN отображаются только по актуальным данным проверки Core.
          </small>
        </div>
      </div>
      <p className="muted">
        Влияние виртуального IP поставщика определяет Core после сохранения и
        проверки. Этот экран не выпускает и не перевыпускает сертификаты.
      </p>
      {view.identities?.length ? (
        <div className="verified-identities">
          {view.identities.map((identity) => (
            <section key={identity.id} className="verified-identity">
              <b>{identity.id}</b>
              <small>
                {identity.scope === "PROJECT" ? "Весь проект" : identity.scope} · Профиль TLS: {identity.tlsProfileId}
              </small>
              <div>
                <span>DNS: </span>
                {identity.dnsNames.join(", ") || "—"}
              </div>
              <div>
                <span>IP: </span>
                {identity.ipAddresses.join(", ") || "—"}
              </div>
              <div>
                <span>Потребители: </span>
                {identity.consumers
                  .map(
                    (consumer) =>
                      `${consumer.deploymentId}/${consumer.memberId} @ ${consumer.hostId}`,
                  )
                  .join(", ") || "—"}
              </div>
            </section>
          ))}
        </div>
      ) : (
        <p className="muted">
          Core подтвердил проект; потребителей сертификатов нет.
        </p>
      )}
    </article>
  );
}

function sectionHint(kind: PKIKind) {
  if (kind === "authority") return "Только управляемый центр сертификации.";
  if (kind === "profile")
    return "Центр сертификации, назначения ключа, правила SAN и параметры владельца.";
  if (kind === "tls") return "Только ссылка на секрет, без самого пароля.";
  return "Источники: серверы, сервисы, их экземпляры и явные DNS/IP.";
}

function DraftActions({
  commandCount,
  blocked,
  onReview,
  onDiscard,
}: {
  commandCount: number;
  blocked: boolean;
  onReview: () => void;
  onDiscard: () => void;
}) {
  return (
    <div className="actions">
      <span className="muted">{commandCount} / 16 изменений</span>
      {commandCount > 0 && (
        <>
          <button className="outline" disabled={blocked} onClick={onDiscard}>
            Отменить изменения
          </button>
          <button disabled={blocked} onClick={onReview}>
            Просмотреть изменения
          </button>
        </>
      )}
    </div>
  );
}

function CertificateRows({
  kind,
  rows,
  disabled,
  onEdit,
  onDelete,
}: {
  kind: PKIKind;
  rows: Rows;
  disabled: boolean;
  onEdit: (id: string) => void;
  onDelete: (kind: PKIKind, id: string) => Promise<void>;
}) {
  const values = Object.entries(rows).sort(([left], [right]) =>
    left.localeCompare(right),
  );
  if (!values.length)
    return <p className="muted">Нет сохранённых или черновых записей.</p>;
  return (
    <div className="certificate-rows">
      {values.map(([id, entity]) => (
        <div className="certificate-row" key={id}>
          <div>
            <b>{id}</b>
            <small>{rowSummary(kind, entity)}</small>
          </div>
          <div className="actions">
            <button
              className="link"
              disabled={disabled}
              onClick={() => onEdit(id)}
            >
              Изменить
            </button>
            <button
              className="link danger"
              disabled={disabled}
              onClick={() => void onDelete(kind, id)}
            >
              Удалить
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

function rowSummary(kind: PKIKind, entity: PKIEntity) {
  if (kind === "authority") return String(entity.commonName || "MANAGED");
  if (kind === "profile") return `CA: ${String(entity.authorityRef || "—")}`;
  if (kind === "tls")
    return `Profile: ${String(entity.certificateProfileRef || "—")} · ${secretRefLabel(entity.storePasswordSecretRef)}`;
  return `Profile: ${String(entity.profile || "—")} · ${Object.keys(asRecord(entity.sources)).length} sources`;
}

function CertificateDialog({
  kind,
  entityId,
  entity,
  authorityIds,
  profileIds,
  sourceOptions,
  disabled,
  pkiPasswordPresent,
  backendError,
  onSetPKIStorePassword,
  onClose,
  onSubmit,
}: {
  kind: PKIKind;
  entityId?: string;
  entity?: PKIEntity;
  authorityIds: string[];
  profileIds: string[];
  sourceOptions: CertificateSourceOptions;
  disabled: boolean;
  pkiPasswordPresent: boolean;
  backendError?: string;
  onSetPKIStorePassword?: (value: string) => Promise<SessionCredentialStatus>;
  onClose: () => void;
  onSubmit: (id: string, entity: PKIEntity) => Promise<boolean>;
}) {
  const modal = useRef<HTMLDialogElement>(null);
  const [tab, setTab] = useState(0);
  const tabs = dialogTabs[kind];
  useEffect(() => {
    const element = modal.current!;
    const trigger = document.activeElement;
    if (typeof element.showModal === "function") element.showModal();
    else element.setAttribute("open", "");
    return () => {
      if (typeof element.close === "function") element.close();
      if (trigger instanceof HTMLElement && trigger.isConnected)
        trigger.focus();
    };
  }, []);
  const existing = asRecord(entity);
  const [id, setID] = useState(entityId || "");
  const [displayName, setDisplayName] = useState(
    String(existing.displayName || ""),
  );
  const [commonName, setCommonName] = useState(
    String(existing.commonName || ""),
  );
  const [authorityRef, setAuthorityRef] = useState(
    String(existing.authorityRef || authorityIds[0] || ""),
  );
  const [profileRef, setProfileRef] = useState(
    String(
      existing.certificateProfileRef || existing.profile || profileIds[0] || "",
    ),
  );
  const [scope, setScope] = useState(String(existing.scope || ""));
  const [secretInput, setSecretInput] = useState("");
  const [keyAlgorithm, setKeyAlgorithm] = useState(
    String(existing.keyAlgorithm || ""),
  );
  const [keySize, setKeySize] = useState(
    existing.keySize === undefined ? "" : String(existing.keySize),
  );
  const [validityDays, setValidityDays] = useState(
    existing.validityDays === undefined ? "" : String(existing.validityDays),
  );
  const [usages, setUsages] = useState(stringList(existing.usages));
  const [usagesPresent, setUsagesPresent] = useState(
    Object.hasOwn(existing, "usages"),
  );
  const [sanPolicy, setSanPolicy] = useState(asRecord(existing.sanPolicy));
  const [subject, setSubject] = useState(asRecord(existing.subject));
  const sources = asRecord(existing.sources);
  const [hosts, setHosts] = useState(stringList(sources.hosts));
  const [deployments, setDeployments] = useState(
    stringList(sources.serviceDeployments),
  );
  const [members, setMembers] = useState(
    (Array.isArray(sources.members) ? sources.members : []).flatMap((item) => {
      const value = asRecord(item);
      const deploymentId = value.deploymentId;
      const memberId = value.memberId;
      return typeof deploymentId === "string" && typeof memberId === "string"
        ? [{ deploymentId, memberId }]
        : [];
    }),
  );
  const [dnsNames, setDnsNames] = useState(listText(sources.explicitDnsNames));
  const [ipAddresses, setIPAddresses] = useState(
    listText(sources.explicitIpAddresses),
  );
  const [error, setError] = useState("");
  const [appendFailed, setAppendFailed] = useState(false);
  const tlsSettingsUnchanged =
    kind === "tls" &&
    !!entityId &&
    Object.keys(existing).every((key) =>
      ["certificateProfileRef", "storePasswordSecretRef", "scope"].includes(
        key,
      ),
    ) &&
    String(existing.certificateProfileRef || "") === profileRef &&
    String(existing.storePasswordSecretRef || "") ===
      "runtime:pki-store-password" &&
    String(existing.scope || "") === scope;
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setAppendFailed(false);
    const invalid = event.currentTarget.querySelector<
      HTMLInputElement | HTMLSelectElement
    >("input:invalid, select:invalid");
    if (invalid) {
      const panel = invalid.closest<HTMLElement>("[data-panel]");
      if (panel) flushSync(() => setTab(Number(panel.dataset.panel)));
      invalid.focus();
      invalid.reportValidity();
      return;
    }
    if (kind === "tls" && secretInput.length > 0) {
      if (secretTooLong(secretInput)) { setError(secretLimitMessage); return; }
      if (!onSetPKIStorePassword) {
        setError("Не удалось сохранить пароль в текущем сеансе.");
        return;
      }
      try {
        await onSetPKIStorePassword(secretInput);
        setSecretInput("");
      } catch (reason) {
        const code = reason instanceof Error ? reason.message : String(reason);
        setError(
          code === "PKI_STORE_PASSWORD_INPUT_INVALID"
            ? "Пароль не соответствует допустимым ограничениям."
            : code === "PKI_STORE_PASSWORD_UNAVAILABLE"
              ? "Сначала сохраните учётные данные для выбранного узла выполнения."
              : "Не удалось сохранить пароль в текущем сеансе.",
        );
        return;
      }
    }
    const result = entityFor(kind, {
      displayName,
      commonName,
      authorityRef,
      profileRef,
      scope,
      keyAlgorithm,
      keySize,
      validityDays,
      usages,
      usagesPresent,
      sanPolicy,
      subject,
      hosts,
      deployments,
      members,
      dnsNames,
      ipAddresses,
    });
    if (!result)
      return setError("Проверьте поля области применения сертификатов.");
    setError("");
    if (tlsSettingsUnchanged) {
      onClose();
      return;
    }
    if (!(await onSubmit(id.trim(), result))) setAppendFailed(true);
  };
  function changeUsages(value: string[]) {
    setUsagesPresent(true);
    setUsages(value);
  }
  const panels = [
    <>
      <label>
        ID
        <input
          value={id}
          disabled={!!entityId || disabled}
          onChange={(event) => setID(event.target.value)}
          required
          pattern=".*\S.*"
        />
      </label>
      {kind !== "tls" && (
        <OptionalText
          label="Отображаемое имя"
          value={displayName}
          onChange={setDisplayName}
        />
      )}
      {kind === "authority" && (
        <>
          <label>
            Общее имя (CN)
            <input
              value={commonName}
              onChange={(event) => setCommonName(event.target.value)}
              required
            />
          </label>
          <OptionalNumber
            label="Срок действия (дней)"
            value={validityDays}
            onChange={setValidityDays}
          />
        </>
      )}
      {kind === "profile" && (
        <>
          <ReferenceSelect
            label="Центр сертификации"
            value={authorityRef}
            values={authorityIds}
            onChange={setAuthorityRef}
          />
          <div className="pki-key-fields">
            <label>
              Алгоритм ключа
              <select
                value={keyAlgorithm}
                onChange={(event) => setKeyAlgorithm(event.target.value)}
              >
                <option value="">Наследуется</option>
                <option>RSA</option>
                <option>EC</option>
              </select>
            </label>
            <OptionalNumber
              label="Размер ключа"
              min={2048}
              value={keySize}
              onChange={setKeySize}
            />
            <OptionalNumber
              label="Срок действия (дней)"
              value={validityDays}
              onChange={setValidityDays}
            />
          </div>
          <fieldset className="pki-usages">
            <legend>Назначение сертификата</legend>
            {["serverAuth", "clientAuth"].map((usage) => (
              <label key={usage}>
                <input
                  type="checkbox"
                  checked={usages.includes(usage)}
                  onChange={(event) =>
                    changeUsages(
                      event.target.checked
                        ? [...usages, usage]
                        : usages.filter((item) => item !== usage),
                    )
                  }
                />
                {usage === "serverAuth"
                  ? "Серверная аутентификация"
                  : "Клиентская аутентификация"}
              </label>
            ))}
          </fieldset>
        </>
      )}
      {(kind === "tls" || kind === "scope") && (
        <>
          <ReferenceSelect
            label="Профиль сертификата"
            value={profileRef}
            values={profileIds}
            onChange={setProfileRef}
          />
          <label>
            Область применения
            <select
              value={scope}
              onChange={(event) => setScope(event.target.value)}
            >
              <option value="">Наследуется</option>
              <option value="HOST">Сервер</option>
              <option value="MEMBER">Экземпляр</option>
              <option value="DEPLOYMENT">Развёртывание</option>
              {kind === "tls" && <option value="PROJECT">Весь проект</option>}
            </select>
          </label>
        </>
      )}
      {kind === "tls" && (
        <>
          <label>
            Пароль хранилищ PKCS#12
            <input
              type="password"
              autoComplete="new-password"
              value={secretInput}
              onChange={(event) => setSecretInput(event.target.value)}
              placeholder={
                pkiPasswordPresent
                  ? "Сохранён в текущем сеансе; введите новый для замены"
                  : "Введите пароль для хранилищ PKCS#12"
              }
              disabled={disabled}
            />
          </label>
          <p className="muted" role="status">
            {pkiPasswordPresent
              ? "Пароль хранится только в текущем сеансе. Для замены введите новый; проект содержит только фиксированную ссылку на секрет."
              : "Пароль сохранится только в текущем сеансе. Проект содержит только фиксированную ссылку на секрет."}
          </p>
        </>
      )}
    </>,
    kind === "profile" ? (
      <div className="pki-policy">
        {Object.keys(policyLabels).map((key) => (
          <label key={key}>
            {policyLabels[key]}
            <select
              aria-label={policyLabels[key]}
              value={
                typeof sanPolicy[key] === "boolean"
                  ? String(sanPolicy[key])
                  : ""
              }
              onChange={(event) => {
                const next = { ...sanPolicy };
                if (event.target.value === "") delete next[key];
                else next[key] = event.target.value === "true";
                setSanPolicy(next);
              }}
            >
              <option value="">Наследуется</option>
              <option value="true">Включено</option>
              <option value="false">Выключено</option>
            </select>
          </label>
        ))}
      </div>
    ) : (
      <div className="pki-source-options">
        <ReferenceChoices
          label="Серверы"
          values={sourceOptions.hosts}
          selected={hosts}
          onChange={setHosts}
        />
        <ReferenceChoices
          label="Развёртывания"
          values={sourceOptions.deployments}
          selected={deployments}
          onChange={setDeployments}
        />
        <MemberChoices
          values={sourceOptions.members}
          selected={members}
          onChange={setMembers}
        />
      </div>
    ),
    kind === "profile" ? (
      <div className="pki-grid">
        {Object.keys(subjectLabels).map((key) => (
          <label key={key}>
            {subjectLabels[key]} ({key})
            <input
              value={String(subject[key] || "")}
              onChange={(event) =>
                setSubject({ ...subject, [key]: event.target.value })
              }
            />
          </label>
        ))}
      </div>
    ) : (
      <div className="pki-grid">
        <OptionalText
          label="Явные DNS-имена"
          value={dnsNames}
          onChange={setDnsNames}
        />
        <OptionalText
          label="Явные IP-адреса"
          value={ipAddresses}
          onChange={setIPAddresses}
        />
      </div>
    ),
  ];
  return (
    <dialog
      className={"certificate-dialog pki-dialog-" + kind}
      ref={modal}
      aria-labelledby="pki-dialog-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!disabled) onClose();
      }}
    >
      <form noValidate onSubmit={submit}>
        <div className="pki-titlebar">
          <h2 id="pki-dialog-title">{dialogTitles[kind]}</h2>
          <button
            type="button"
            className="pki-close"
            aria-label="Закрыть"
            onClick={onClose}
            disabled={disabled}
          >
            ×
          </button>
        </div>
        {!!tabs.length && (
          <div
            className="pki-tabs"
            role="tablist"
            aria-label="Настройки записи"
          >
            {tabs.map((name, index) => (
              <button
                key={name}
                type="button"
                role="tab"
                id={`pki-tab-${index}`}
                aria-controls={`pki-panel-${index}`}
                aria-selected={tab === index}
                tabIndex={tab === index ? 0 : -1}
                onClick={() => setTab(index)}
                onKeyDown={(event) => {
                  let next = index;
                  switch (event.key) {
                    case "ArrowRight":
                      next = (index + 1) % tabs.length;
                      break;
                    case "ArrowLeft":
                      next = (index + tabs.length - 1) % tabs.length;
                      break;
                    case "Home":
                      next = 0;
                      break;
                    case "End":
                      next = tabs.length - 1;
                      break;
                    default:
                      return;
                  }
                  event.preventDefault();
                  setTab(next);
                  modal.current
                    ?.querySelector<HTMLButtonElement>("#pki-tab-" + next)
                    ?.focus();
                }}
              >
                {name}
              </button>
            ))}
          </div>
        )}
        <div className="pki-body">
          {panels.slice(0, tabs.length || 1).map((content, index) => (
            <div
              key={index}
              id={`pki-panel-${index}`}
              data-panel={index}
              hidden={tab !== index}
              role={tabs.length ? "tabpanel" : undefined}
              aria-labelledby={tabs.length ? "pki-tab-" + index : undefined}
            >
              <div
                className={
                  index === 0 ? "pki-grid pki-main pki-" + kind : undefined
                }
              >
                {content}
              </div>
            </div>
          ))}
        </div>
        {(error || appendFailed) && (
          <p className="field-error" role="alert">
            {error || backendError || "Изменение не добавлено в черновик."}
          </p>
        )}
        <div className="pki-footer">
          <button type="button" className="outline" onClick={onClose}>
            Отмена
          </button>
          <button
            disabled={disabled || (tlsSettingsUnchanged && !secretInput)}
            type="submit"
          >
            {tlsSettingsUnchanged && secretInput
              ? "Сохранить пароль в сеансе"
              : "Добавить в черновик"}
          </button>
        </div>
      </form>
    </dialog>
  );
}

function OptionalText({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label>
      {label}
      <input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder="Наследуется"
      />
    </label>
  );
}
function OptionalNumber({
  min = 1,
  label,
  value,
  onChange,
}: {
  min?: number;
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label>
      {label}
      <input
        type="number"
        min={min}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder="Наследуется"
      />
    </label>
  );
}
function ReferenceSelect({
  label,
  value,
  values,
  onChange,
}: {
  label: string;
  value: string;
  values: string[];
  onChange: (value: string) => void;
}) {
  return (
    <label>
      {label}
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        required
      >
        <option value="">Выберите</option>
        {values.map((item) => (
          <option key={item}>{item}</option>
        ))}
      </select>
    </label>
  );
}

function ReferenceChoices({
  label,
  values,
  selected,
  onChange,
}: {
  label: string;
  values: string[];
  selected: string[];
  onChange: (value: string[]) => void;
}) {
  const options = [...new Set([...values, ...selected])].sort();
  return (
    <fieldset>
      <legend>{label}</legend>
      {!options.length && (
        <small>Нет доступных записей в текущем черновике.</small>
      )}
      {options.map((value) => (
        <label key={value}>
          <input
            type="checkbox"
            checked={selected.includes(value)}
            onChange={(event) =>
              onChange(
                event.target.checked
                  ? [...selected, value]
                  : selected.filter((item) => item !== value),
              )
            }
          />
          {value}
        </label>
      ))}
    </fieldset>
  );
}

function MemberChoices({
  values,
  selected,
  onChange,
}: {
  values: Array<{ deploymentId: string; memberId: string }>;
  selected: Array<{ deploymentId: string; memberId: string }>;
  onChange: (value: Array<{ deploymentId: string; memberId: string }>) => void;
}) {
  const key = (value: { deploymentId: string; memberId: string }) =>
    `${value.deploymentId}\u0000${value.memberId}`;
  const options = [
    ...new Map(
      [...values, ...selected].map((value) => [key(value), value]),
    ).values(),
  ];
  return (
    <fieldset>
      <legend>Экземпляры</legend>
      {!options.length && (
        <small>В текущем черновике нет размещённых экземпляров.</small>
      )}
      {options.map((value) => (
        <label key={key(value)}>
          <input
            type="checkbox"
            checked={selected.some((item) => key(item) === key(value))}
            onChange={(event) =>
              onChange(
                event.target.checked
                  ? [...selected, value]
                  : selected.filter((item) => key(item) !== key(value)),
              )
            }
          />
          {value.deploymentId}/{value.memberId}
        </label>
      ))}
    </fieldset>
  );
}

function entityFor(
  kind: PKIKind,
  input: {
    displayName: string;
    commonName: string;
    authorityRef: string;
    profileRef: string;
    scope: string;
    keyAlgorithm: string;
    keySize: string;
    validityDays: string;
    usages: string[];
    usagesPresent: boolean;
    sanPolicy: PKIEntity;
    subject: PKIEntity;
    hosts: string[];
    deployments: string[];
    members: Array<{ deploymentId: string; memberId: string }>;
    dnsNames: string;
    ipAddresses: string;
  },
): PKIEntity | null {
  const optional = (value: string) => value.trim() || undefined;
  const number = (value: string) => (value.trim() ? Number(value) : undefined);
  if (kind === "authority")
    return {
      mode: "MANAGED",
      commonName: input.commonName.trim(),
      ...(optional(input.displayName) && {
        displayName: optional(input.displayName),
      }),
      ...(number(input.validityDays) !== undefined && {
        validityDays: number(input.validityDays),
      }),
    };
  if (kind === "profile") {
    const subject = Object.fromEntries(
      Object.entries(input.subject).filter(([, value]) => String(value).trim()),
    );
    return {
      authorityRef: input.authorityRef,
      sanPolicy: input.sanPolicy,
      ...(optional(input.displayName) && {
        displayName: optional(input.displayName),
      }),
      ...(optional(input.keyAlgorithm) && {
        keyAlgorithm: optional(input.keyAlgorithm),
      }),
      ...(number(input.keySize) !== undefined && {
        keySize: number(input.keySize),
      }),
      ...(number(input.validityDays) !== undefined && {
        validityDays: number(input.validityDays),
      }),
      ...(input.usagesPresent && { usages: input.usages }),
      ...(Object.keys(subject).length && { subject }),
    };
  }
  if (kind === "tls")
    return {
      certificateProfileRef: input.profileRef,
      storePasswordSecretRef: "runtime:pki-store-password",
      ...(optional(input.scope) && { scope: optional(input.scope) }),
    };
  const sources: PKIEntity = {};
  const add = (key: string, values: string[]) => {
    if (values.length) sources[key] = values;
  };
  add("hosts", input.hosts);
  add("serviceDeployments", input.deployments);
  if (input.members.length) sources.members = input.members;
  add("explicitDnsNames", parseList(input.dnsNames));
  add("explicitIpAddresses", parseList(input.ipAddresses));
  return {
    profile: input.profileRef,
    sources,
    ...(optional(input.displayName) && {
      displayName: optional(input.displayName),
    }),
    ...(optional(input.scope) && { scope: optional(input.scope) }),
  };
}
