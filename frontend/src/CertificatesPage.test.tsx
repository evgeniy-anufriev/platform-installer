import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ComponentProps } from "react";
import { describe, expect, it, vi } from "vitest";
import { type CertificateIntent, CertificatesPage } from "./CertificatesPage";
import type { OpenResult } from "./backend";

const managed = {
  projectRevision: "sha256:revision",
  servers: {},
  deployments: {},
  pki: {
    authorities: {
      "platform.ca": { mode: "MANAGED", commonName: "Platform CA" },
    },
    profiles: {
      "server.profile": {
        authorityRef: "platform.ca",
        sanPolicy: { includeHostDns: false },
        usages: [],
      },
    },
    tlsProfiles: {
      "infrastructure.tls": {
        certificateProfileRef: "server.profile",
        storePasswordSecretRef: "runtime:actual-secret-name",
      },
    },
    scopes: {},
  },
} as unknown as OpenResult["managed"];

function props(
  overrides: Partial<ComponentProps<typeof CertificatesPage>> = {},
) {
  return {
    managed,
    intents: [] as CertificateIntent[],
    busy: false,
    structuralDisabled: false,
    commandCount: 0,
    sourceOptions: {
      hosts: ["node1"],
      deployments: ["kafka-main"],
      members: [{ deploymentId: "kafka-main", memberId: "kafka-kafka-1" }],
    },
    onAppend: vi.fn().mockResolvedValue(true),
    onReview: vi.fn(),
    onDiscard: vi.fn(),
    ...overrides,
  };
}

describe("UI-01G2 CertificatesPage", () => {
  it("shows ordered PKI navigation and the independent TLS/scope branches", async () => {
    render(<CertificatesPage {...props()} />);
    expect(
      screen.queryByText(/Пустые поля наследуют значения роли/),
    ).toBeNull();

    const navigation = screen.getByRole("navigation", {
      name: "Разделы сертификатов",
    });
    expect(
      within(navigation)
        .getAllByRole("button")
        .map((button) => button.getAttribute("aria-label")),
    ).toEqual([
      "Управляемые центры сертификации",
      "Профили сертификатов",
      "Профили TLS",
      "Области применения сертификатов",
    ]);
    expect(
      screen.getByRole("img", {
        name: /от него независимо зависят профиль TLS и область применения/,
      }),
    ).toBeTruthy();
    expect(
      screen
        .getByRole("button", {
          name: "Управляемые центры сертификации",
        })
        .getAttribute("aria-current"),
    ).toBe("page");

    await userEvent.click(
      screen.getByRole("button", { name: "Профили сертификатов" }),
    );
    expect(
      screen
        .getByRole("button", { name: "Профили сертификатов" })
        .getAttribute("aria-current"),
    ).toBe("page");
    expect(
      screen.getByRole("heading", { name: "Профили сертификатов" }),
    ).toBeTruthy();
  });

  it("sets and replaces the Java-store password in the active session", async () => {
    const user = userEvent.setup();
    const onAppend = vi.fn().mockResolvedValue(true);
    const onSetPKIStorePassword = vi.fn().mockResolvedValue({
      status: "PRESENT",
      sudoPasswordStatus: "NOT_PROVIDED",
      pkiStorePasswordStatus: "PRESENT",
    });
    const canonicalManaged = {
      ...managed!,
      pki: {
        ...managed!.pki,
        tlsProfiles: {
          "infrastructure.tls": {
            certificateProfileRef: "server.profile",
            storePasswordSecretRef: "runtime:pki-store-password",
          },
        },
      },
    } as unknown as OpenResult["managed"];
    const base = props({
      managed: canonicalManaged,
      onAppend,
      onSetPKIStorePassword,
    });
    const view = render(
      <CertificatesPage
        {...base}
        credentialStatus={{
          status: "PRESENT",
          sudoPasswordStatus: "NOT_PROVIDED",
          pkiStorePasswordStatus: "MISSING",
        }}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Профили TLS" }));
    await user.click(screen.getByRole("button", { name: "Изменить" }));
    let input = screen.getByLabelText("Пароль хранилищ PKCS#12");
    await user.type(input, "first-test-password");
    await user.click(
      screen.getByRole("button", { name: "Сохранить пароль в сеансе" }),
    );
    expect(onSetPKIStorePassword).toHaveBeenNthCalledWith(
      1,
      "first-test-password",
    );
    expect(onAppend).not.toHaveBeenCalled();
    expect(screen.queryByLabelText("Пароль хранилищ PKCS#12")).toBeNull();

    view.rerender(
      <CertificatesPage
        {...base}
        credentialStatus={{
          status: "PRESENT",
          sudoPasswordStatus: "NOT_PROVIDED",
          pkiStorePasswordStatus: "PRESENT",
        }}
      />,
    );
    expect(screen.getByText(/Пароль PKCS#12 сохранён в текущем сеансе/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Изменить" }));
    input = screen.getByLabelText("Пароль хранилищ PKCS#12");
    await user.type(input, "replacement-test-password");
    await user.click(
      screen.getByRole("button", { name: "Сохранить пароль в сеансе" }),
    );
    expect(onSetPKIStorePassword).toHaveBeenNthCalledWith(
      2,
      "replacement-test-password",
    );
    expect(onAppend).not.toHaveBeenCalled();
  });

  it.each(["HOST", "PROJECT"])("adds a TLS profile draft with scope %s along with the password", async (scope) => {
    const user = userEvent.setup();
    const onAppend = vi.fn().mockResolvedValue(true);
    const onSetPKIStorePassword = vi.fn().mockResolvedValue({
      status: "PRESENT",
      sudoPasswordStatus: "NOT_PROVIDED",
      pkiStorePasswordStatus: "PRESENT",
    });
    render(<CertificatesPage {...props({ onAppend, onSetPKIStorePassword })} />);
    await user.click(screen.getByRole("button", { name: "Профили TLS" }));
    await user.click(screen.getByRole("button", { name: "Изменить" }));
    await user.selectOptions(screen.getByLabelText("Область применения"), scope);
    await user.type(screen.getByLabelText("Пароль хранилищ PKCS#12"), "test-password");
    await user.click(screen.getByRole("button", { name: "Добавить в черновик" }));
    expect(onSetPKIStorePassword).toHaveBeenCalledWith("test-password");
    expect(onAppend).toHaveBeenCalledWith({
      operation: "UpdateTLSProfile",
      entityId: "infrastructure.tls",
      entity: {
        certificateProfileRef: "server.profile",
        storePasswordSecretRef: "runtime:pki-store-password",
        scope,
      },
    });
  });

  it("uses typed scope intent for direct source inputs without calculating SAN", async () => {
    const onAppend = vi.fn().mockResolvedValue(true);
    render(<CertificatesPage {...props({ onAppend })} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Области применения сертификатов" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Добавить" }));
    await userEvent.type(screen.getByLabelText("ID"), "kafka.scope");
    await userEvent.selectOptions(
      screen.getByLabelText("Профиль сертификата"),
      "server.profile",
    );
    await userEvent.click(screen.getByRole("tab", { name: "Источники" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "node1" }));
    await userEvent.click(
      screen.getByRole("checkbox", { name: "kafka-main/kafka-kafka-1" }),
    );
    await userEvent.click(screen.getByRole("tab", { name: "DNS и IP" }));
    await userEvent.type(
      screen.getByLabelText("Явные DNS-имена"),
      "kafka.example.test",
    );
    await userEvent.type(
      screen.getByLabelText("Явные IP-адреса"),
      "192.0.2.10",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Добавить в черновик" }),
    );
    expect(onAppend).toHaveBeenCalledWith({
      operation: "CreateCertificateScope",
      entityId: "kafka.scope",
      entity: {
        profile: "server.profile",
        sources: {
          hosts: ["node1"],
          members: [{ deploymentId: "kafka-main", memberId: "kafka-kafka-1" }],
          explicitDnsNames: ["kafka.example.test"],
          explicitIpAddresses: ["192.0.2.10"],
        },
      },
    });
    expect(screen.queryByText(/SAN preview/i)).toBeNull();
  });

  it("masks stored SecretRef and never renders its runtime name", async () => {
    render(<CertificatesPage {...props()} />);
    await userEvent.click(screen.getByRole("button", { name: "Профили TLS" }));
    expect(screen.getByText(/runtime:••••/)).toBeTruthy();
    expect(screen.queryByText("runtime:actual-secret-name")).toBeNull();
  });

  it("retains an explicit empty usages array on complete profile update", async () => {
    const onAppend = vi.fn().mockResolvedValue(true);
    render(<CertificatesPage {...props({ onAppend })} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Профили сертификатов" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Изменить" }));
    await userEvent.click(
      screen.getByRole("button", { name: "Добавить в черновик" }),
    );
    expect(onAppend).toHaveBeenCalledWith({
      operation: "UpdateCertificateProfile",
      entityId: "server.profile",
      entity: {
        authorityRef: "platform.ca",
        sanPolicy: { includeHostDns: false },
        usages: [],
      },
    });
  });

  it.each(["Управляемые центры сертификации", "Профили TLS"])("opens %s without inner tabs", async (name) => {
    render(<CertificatesPage {...props()} />);
    await userEvent.click(screen.getByRole("button", { name }));
    await userEvent.click(screen.getByRole("button", { name: "Изменить" }));
    expect(within(screen.getByRole("dialog")).queryByRole("tablist")).toBeNull();
  });

  it("returns to the invalid field and keeps edits on other tabs", async () => {
    const onAppend = vi.fn().mockResolvedValue(true);
    render(<CertificatesPage {...props({ onAppend })} />);
    await userEvent.click(screen.getByRole("button", { name: "Профили сертификатов" }));
    await userEvent.click(screen.getByRole("button", { name: "Добавить" }));
    await userEvent.click(screen.getByRole("tab", { name: "Субъект" }));
    await userEvent.type(screen.getByLabelText("Организация (O)"), "Example");
    await userEvent.click(screen.getByRole("button", { name: "Добавить в черновик" }));
    expect(onAppend).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(screen.getByLabelText("ID"));
    expect(screen.getByRole("tab", { name: "Основные" }).getAttribute("aria-selected")).toBe("true");
    await userEvent.type(screen.getByLabelText("ID"), "new-profile");
    await userEvent.click(screen.getByRole("button", { name: "Добавить в черновик" }));
    expect(onAppend).toHaveBeenCalledWith(expect.objectContaining({entity: expect.objectContaining({subject: {O: "Example"}})}));
  });

  it("keeps explicit false distinct from inherited SAN policy", async () => {
    render(<CertificatesPage {...props()} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Профили сертификатов" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Изменить" }));
    await userEvent.click(screen.getByRole("tab", { name: "Правила SAN" }));
    const selector = screen.getByLabelText(
      "DNS-имена серверов",
    ) as HTMLSelectElement;
    expect(selector.value).toBe("false");
    await userEvent.selectOptions(selector, "");
    expect(selector.value).toBe("");
  });

  it("renders current Core identity evidence without a separate verification action", () => {
    render(
      <CertificatesPage
        {...props({
          verification: { status: "VERIFIED" },
          verifiedPKI: {
            status: "CURRENT",
            identities: [
              {
                id: "platform-tls--kafka-main",
                scope: "DEPLOYMENT",
                tlsProfileId: "platform-tls",
                dnsNames: ["kafka.example.test"],
                ipAddresses: ["192.0.2.44"],
                consumers: [
                  {
                    deploymentId: "kafka-main",
                    memberId: "kafka-kafka-1",
                    hostId: "node1",
                  },
                ],
              },
            ],
          },
        })}
      />,
    );
    expect(screen.getByText("kafka.example.test")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Проверить" })).toBeNull();
    expect(screen.getByText("192.0.2.44")).toBeTruthy();
    expect(screen.getByText(/kafka-main\/kafka-kafka-1 @ node1/)).toBeTruthy();
  });

  it("does not render identity or SAN rows from invalid evidence", () => {
    render(
      <CertificatesPage
        {...props({
          verification: {
            status: "INVALID",
            findings: [
              {
                code: "CERTIFICATE_REISSUE_REQUIRED",
                severity: "BLOCKED",
                summary: "Certificate reissue is required",
              },
            ],
          },
          verifiedPKI: {
            status: "INVALID",
            findings: [
              {
                code: "CERTIFICATE_REISSUE_REQUIRED",
                severity: "BLOCKED",
                summary: "Certificate reissue is required",
              },
            ],
          },
        })}
      />,
    );
    expect(screen.queryByText(/CERTIFICATE_REISSUE_REQUIRED/)).toBeNull();
    expect(screen.queryByText("kafka.example.test")).toBeNull();
  });

  it("omits a separate stale verification panel", () => {
    render(
      <CertificatesPage
        {...props({
          verification: { status: "STALE" },
          verifiedPKI: undefined,
        })}
      />,
    );
    expect(
      screen.queryByText(
        "Проверка устарела: запустите проверку сохранённой ревизии снова.",
      ),
    ).toBeNull();
    expect(screen.queryByText("Проект ещё не проверен Core.")).toBeNull();
  });

  it("leaves verification errors to the Project page", () => {
    render(
      <CertificatesPage
        {...props({
          verification: {
            status: "UNVERIFIED",
            error: {
              code: "PROJECT_SNAPSHOT_FAILED",
              message:
                "Core не смог построить снимок проекта. Проект на диске не изменён.",
            },
          },
          verifiedPKI: { status: "NOT_VERIFIED" },
        })}
      />,
    );

    expect(
      screen.queryByText(
        "Core не смог построить снимок проекта. Проект на диске не изменён.",
      ),
    ).toBeNull();
    expect(screen.queryByText("Проект ещё не проверен Core.")).toBeNull();
  });
});
