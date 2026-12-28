import { useState } from "react";
import { describe, it, expect, vi } from "vitest";
import {
  render,
  screen,
  within,
  waitFor,
  fireEvent,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApplicationsPage } from "./ApplicationsPage";
import {
  applicationDraft,
  objectValue,
  type ApplicationIntent,
} from "./application-draft";
import type { OpenResult, RuntimeSecretDescriptorOperation } from "./backend";

const managed = {
  projectRevision: "revision",
  servers: {
    node1: {
      hostId: "node1",
    },
  },
  deployments: {
    docker: {
      serviceType: "docker",
    },
  },
  hostPlacements: [{ deploymentId: "docker", hostId: "node1", roles: [] }],
  applicationLibraries: {
    sdku: {
      libraryRef: "sdku@1.0.0",
      runtimeRef: "docker",
      applications: {
        gateway: {
          overrides: {
            ports: {
              http: {
                published: 28480,
              },
            },
            parameters: {
              PASSWORD: "user-owned-parameter",
            },
          },
        },
      },
    },
  },
  applicationPlacements: {
    node1: {
      sdku: {
        overrides: {},
      },
    },
  },
  applicationPackages: {
    "library:sdku@1.0.0": {
      kind: "library",
      ref: "sdku@1.0.0",
      definition: {
        slots: {
          gateway: {
            applicationRef: "gateway@1.0.0",
          },
        },
      },
    },
    "application:gateway@1.0.0": {
      kind: "application",
      ref: "gateway@1.0.0",
      definition: {
        defaults: {
          image: "approved/gateway:1",
          ports: {
            http: {
              published: 10101,
              container: 8080,
            },
          },
          accounts: {
            postgres: {
              mode: "managed",
              credentials: {
                username: {
                  source: {
                    kind: "literal",
                    value: "qa",
                  },
                },
                password: {
                  source: {
                    kind: "runtime_secret_ref",
                    ref: "qa-password",
                  },
                },
              },
            },
          },
        },
        connections: {
          postgres: {
            library_binding: "db",
          },
          kafka: {
            library_binding: "messaging",
          },
        },
      },
    },
  },
} as unknown as NonNullable<OpenResult["managed"]>;
function Harness({
  calls,
  dirty = vi.fn(),
  accept = true,
  snapshot,
  view = managed,
  importCompleted = false,
}: {
  calls: ApplicationIntent[];
  dirty?: (value: boolean) => void;
  accept?: boolean;
  snapshot?: OpenResult["snapshot"];
  view?: NonNullable<OpenResult["managed"]>;
  importCompleted?: boolean;
}) {
  const [intents, setIntents] = useState<ApplicationIntent[]>([]);
  return (
    <ApplicationsPage
      managed={view}
      importCompleted={importCompleted}
      snapshot={snapshot}
      intents={intents}
      busy={false}
      onAppend={async (c) => {
        if (!accept) return false;
        calls.push(c);
        setIntents((v) => [...v, c]);
        return true;
      }}
      onAmend={async (previous, next) => {
        if (next) calls.push(next);
        setIntents((v) =>
          v.flatMap((i) => (i === previous ? (next ? [next] : []) : [i])),
        );
        return true;
      }}
      onReview={vi.fn()}
      onInstallation={vi.fn()}
      onDirtyChange={dirty}
      draftActive={false}
      onImport={vi.fn().mockResolvedValue(true)}
    />
  );
}
async function selectSlot() {
  await userEvent.click(screen.getByRole("button", { name: "↳ gateway" }));
}
describe("application editor", () => {
  it("accepts application session inputs before project verification without calling Core", async () => {
    let present = false;
    const loadCore = vi.fn();
    const structural = vi.fn();
    const loadPending = vi.fn(
      async (): Promise<RuntimeSecretDescriptorOperation> => ({
        status: "READY",
        projectRevision: "revision",
        applicationSecretAvailability: { "pending-field": present },
        applicationInputs: [
          {
            requirementRef: "pending-field",
            purpose: "APPLICATION_SECRET",
            providerDeployment: null,
            applicationLibraries: ["sdku"],
            hosts: [],
            operations: [],
            sourceRef: "qa-password",
            displayLabel: "Password",
          },
        ],
      }),
    );
    const save = vi.fn(async () => {
      present = true;
    });
    const props = {
      managed,
      snapshot: undefined,
      intents: [],
      busy: false,
      draftActive: false,
      onAppend: structural,
      onAmend: structural,
      onReview: structural,
      onInstallation: vi.fn(),
      onDirtyChange: vi.fn(),
      onImport: vi.fn(),
      loadSecrets: loadCore,
      loadPendingSecrets: loadPending,
      saveSecrets: save,
      loadSecretStatuses: vi.fn(async () => ({
        projectRevision: "revision",
        applications: { sdku: { "": false, gateway: present } },
      })),
    };
    const view = render(<ApplicationsPage {...props} />);
    const libraryRow = await screen.findByRole("button", {
      name: /^sdku.*Секреты не заданы/,
    });
    expect(within(libraryRow).getByTitle("Секреты не заданы").textContent).toBe(
      "!Секреты не заданы",
    );
    const row = await screen.findByRole("button", {
      name: /↳ gateway.*Секреты не заданы/,
    });
    await userEvent.click(row);
    await userEvent.click(screen.getByRole("button", { name: "Секреты" }));
    const password = screen.getByLabelText(
      "postgres: Пароль",
    ) as HTMLInputElement;
    expect(password.disabled).toBe(false);
    await userEvent.type(password, "synthetic-before-verify");
    await userEvent.click(
      screen.getByRole("button", {
        name: "Сохранить в сессии: postgres: Пароль",
      }),
    );
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(
        expect.objectContaining({
          pendingApplicationInput: true,
          applicationLibrary: "sdku",
          applicationSlot: "gateway",
          applicationRequirementRef: "pending-field",
          descriptorSetFingerprint: "",
          values: { "pending-field": "synthetic-before-verify" },
        }),
      ),
    );
    await screen.findByText("Секрет задан");
    await screen.findByRole("button", { name: /↳ gateway.*Секреты заданы/ });
    expect(within(libraryRow).getByTitle("Секреты не заданы")).toBeTruthy();
    expect(loadCore).not.toHaveBeenCalled();
    expect(structural).not.toHaveBeenCalled();
    view.rerender(<ApplicationsPage {...props} draftActive={true} />);
    expect(
      (screen.getByLabelText("postgres: Пароль") as HTMLInputElement).disabled,
    ).toBe(true);
  });
  it("offers placement only on hosts of the selected runtime without rewriting saved placements", async () => {
    const view = structuredClone(managed);
    Object.assign(view.servers, {
      node2: { hostId: "node2" },
      node3: { hostId: "node3" },
      node4: { hostId: "node4" },
    });
    Object.assign(view.deployments, {
      other: { serviceType: "docker" },
      pg: { serviceType: "postgresql" },
    });
    view.hostPlacements = [
      { deploymentId: "docker", hostId: "node1", roles: [] },
      { deploymentId: "other", hostId: "node3", roles: [] },
      { deploymentId: "pg", hostId: "node4", roles: [] },
    ];
    view.memberPlacements = [
      {
        deploymentId: "docker",
        hostId: "node2",
        memberId: "runtime-2",
        roles: [],
      },
    ] as unknown as NonNullable<typeof view.memberPlacements>;
    objectValue(view.applicationPlacements).node3 = {
      sdku: { overrides: { parameters: { retained: "value" } } },
    };
    const original = structuredClone(view);
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
    const placement = within(
      screen.getByText("Размещение", { selector: "h3" }).closest("section")!,
    );
    expect(placement.getAllByRole("checkbox")).toHaveLength(2);
    expect(placement.queryByRole("checkbox", { name: "node3" })).toBeNull();
    expect(placement.queryByRole("checkbox", { name: "node4" })).toBeNull();
    expect(calls).toEqual([]);
    await userEvent.click(placement.getByRole("checkbox", { name: "node2" }));
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryPlacement",
      deploymentId: "sdku",
      hostId: "node2",
      placement: {},
    });
    await userEvent.selectOptions(
      screen.getByLabelText("Среда контейнеризации"),
      "other",
    );
    expect(placement.getAllByRole("checkbox")).toHaveLength(1);
    expect(placement.getByRole("checkbox", { name: "node3" })).toHaveProperty(
      "checked",
      true,
    );
    expect(
      calls.some(
        (call) => call.operation === "RemoveApplicationLibraryPlacement",
      ),
    ).toBe(false);
    expect(applicationDraft(view, calls).placements.node1.sdku).toBeDefined();
    expect(view).toEqual(original);
  });

  it("shows an empty placement list when the runtime has no hosts", async () => {
    const view = structuredClone(managed);
    view.hostPlacements = [];
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
    expect(
      screen.getByText("Нет серверов с выбранной средой контейнеризации."),
    ).toBeTruthy();
    expect(screen.queryByRole("checkbox", { name: "node1" })).toBeNull();
    expect(calls).toEqual([]);
  });

  it("omits package, advanced placement and shared-secret source editors without changing their data", async () => {
    const view = structuredClone(managed);
    objectValue(
      view.applicationPackages["library:sdku@1.0.0"].definition,
    ).shared_secrets = {
      shared: { source: { kind: "runtime_secret_ref", ref: "shared-ref" } },
    };
    objectValue(view.applicationLibraries.sdku).shared_secrets = {
      shared: { source: { kind: "runtime_secret_ref", ref: "saved-ref" } },
    };
    const original = structuredClone(view),
      calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
    expect(screen.queryByText("Пакет и управление библиотекой")).toBeNull();
    expect(
      screen.queryByText("Дополнительные настройки размещения"),
    ).toBeNull();
    await userEvent.click(
      screen.getByRole("button", { name: "Ресурсы и секреты" }),
    );
    expect(screen.queryByText("Общие секреты · источники")).toBeNull();
    expect(screen.queryByText("shared · runtime_secret_ref")).toBeNull();
    expect(calls).toEqual([]);
    expect(view).toEqual(original);
  });
  it.each([false, true])(
    "shows library connections with child package present=%s",
    async (childPresent) => {
      const view = structuredClone(managed);
      const definition = objectValue(
        view.applicationPackages["library:sdku@1.0.0"].definition,
      );
      definition.connections = {
        postgres: { library_binding: "database" },
        redis: { library_binding: "cache" },
        sentinel: { library_binding: "cache" },
        vault: { library_binding: "secrets" },
      };
      definition.shared_secrets = {
        storePassword: {
          source: { kind: "pki_credential", binding: "application-pki" },
        },
      };
      if (!childPresent)
        delete view.applicationPackages["application:gateway@1.0.0"];
      const calls: ApplicationIntent[] = [];
      render(<Harness calls={calls} view={view} />);
      await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
      await userEvent.click(
        screen.getByRole("button", { name: "Подключения" }),
      );
      for (const name of ["database", "cache", "secrets", "application-pki"])
        expect(screen.getAllByLabelText("Подключение " + name)).toHaveLength(1);
      expect(screen.queryByLabelText("Подключение messaging") !== null).toBe(
        childPresent,
      );
      expect(calls).toEqual([]);
    },
  );
  it("shows the next step only after a completed package import", () => {
    const rendered = render(<Harness calls={[]} />);
    expect(screen.queryByText(/Пакет успешно импортирован/)).toBeNull();
    rendered.rerender(<Harness calls={[]} importCompleted />);
    expect(screen.getByRole("status").textContent).toContain(
      "Чтобы добавить библиотеку, нажмите «Добавить библиотеку»",
    );
    rendered.rerender(<Harness calls={[]} />);
    expect(screen.queryByText(/Пакет успешно импортирован/)).toBeNull();
  });
  it("uses compact endpoint rows on the application General tab with the existing writer", async () => {
    const view = structuredClone(managed);
    objectValue(
      objectValue(
        view.applicationPackages["application:gateway@1.0.0"].definition,
      ).defaults,
    ).endpoint = { enabled: true, protocol: "http" };
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await selectSlot();
    await userEvent.click(
      screen.getByText("Endpoint · публикация HAProxy / DNS"),
    );
    const legacy = screen.getByRole("group", { name: "Общие настройки endpoint" });
    const input = within(legacy).getByLabelText("protocol");
    expect(input.closest(".application-value-row")).toBeTruthy();
    fireEvent.change(input, { target: { value: "https" } });
    await userEvent.click(
      within(input.closest(".application-value-row")!).getByRole("button", {
        name: "В черновик",
      }),
    );
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride",
      entityId: "gateway",
      setting: "endpoint",
      value: { protocol: "https" },
    });
  });
  it("stages TCP and HTTPS independently in the existing endpoint editor", async () => {
    const view = structuredClone(managed);
    const defaults = objectValue(objectValue(
      view.applicationPackages["application:gateway@1.0.0"].definition,
    ).defaults);
    defaults.endpoint = { enabled: true, listener: "web", protocol: "http" };
    defaults.ports = { web: { container: 8080, published: 18080 }, raw: { container: 9000, published: 19000 } };
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await selectSlot();
    await userEvent.click(screen.getByText("Endpoint · публикация HAProxy / DNS"));
    const saveValue = async (group: string, label: string, value: string) => {
      const input = within(screen.getByRole("group", { name: group })).getByLabelText(label);
      fireEvent.change(input, { target: { value } });
      await userEvent.click(within(input.closest(".application-value-row")!).getByRole("button", { name: "В черновик" }));
    };
    await saveValue("Общие настройки endpoint", "publish_after_ready", "true");
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride", entityId: "gateway",
      setting: "endpoint", value: { publish_after_ready: true },
    });
    const tcp = within(screen.getByRole("group", { name: "Маршрут TCP" }));
    expect(tcp.queryByText(/Добавить параметр/)).toBeNull();
    expect(tcp.getByRole("combobox", { name: "listener" })).toBeTruthy();
    const enabled = tcp.getByRole("combobox", { name: "enabled" });
    fireEvent.change(enabled, { target: { value: "true" } });
    expect(within(enabled.closest(".application-value-row")!).getByRole("button", {name:"В черновик"})).toHaveProperty("disabled",true);
    fireEvent.change(enabled, { target: { value: "false" } });
    const port = tcp.getByRole("spinbutton", { name: "public_port" });
    for (const value of ["0", "1.5", "65536"]) {
      fireEvent.change(port, { target: { value } });
      expect(within(port.closest(".application-value-row")!).getByRole("button", {name:"В черновик"})).toHaveProperty("disabled",true);
    }
    await saveValue("Маршрут TCP", "listener", "raw");
    await saveValue("Маршрут TCP", "public_port", "9000");
    await saveValue("Маршрут TCP", "enabled", "true");
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride", entityId: "gateway", property: "endpoints",
      setting: "tcp", value: { enabled: true, listener: "raw", public_port: 9000 },
    });
    await saveValue("Маршрут HTTPS", "backend_directive", "  http-request set-header X-Example %[src]  ");
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride", entityId: "gateway", property: "endpoints",
      setting: "https", value: { enabled: true, backend_directive: "  http-request set-header X-Example %[src]  " },
    });
    await saveValue("Маршрут HTTPS", "backend_directive", "123");
    expect(calls.at(-1)).toMatchObject({ value: { backend_directive: "123" } });
    await saveValue("Маршрут HTTPS", "enabled", "false");
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride", entityId: "gateway", property: "endpoints",
      setting: "https", value: { enabled: false },
    });
  });
  it("uses compact ENV rows and header Add for library common parameters", async () => {
    const view = structuredClone(managed);
    objectValue(
      view.applicationPackages["library:sdku@1.0.0"].definition,
    ).defaults = { environment: { LIB_ENV: "default" } };
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
    await userEvent.click(
      screen.getByRole("button", { name: "Общие параметры" }),
    );
    const input = screen.getByLabelText("LIB_ENV") as HTMLInputElement;
    expect(input.closest(".application-value-row")).toBeTruthy();
    expect(input.value).toBe("default");
    const add = screen.getByRole("button", { name: "Добавить параметр" });
    expect(add.closest("header")).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Добавить параметр · Общие ENV" }),
    ).toBeNull();
    fireEvent.change(input, { target: { value: "false" } });
    await userEvent.click(
      within(input.closest(".application-value-row")!).getByRole("button", {
        name: "В черновик",
      }),
    );
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride",
      entityId: "",
      setting: "environment",
      value: { LIB_ENV: false },
    });
    expect((screen.getByLabelText("LIB_ENV") as HTMLInputElement).value).toBe(
      "false",
    );
    await userEvent.click(
      within(
        screen.getByLabelText("LIB_ENV").closest(".application-value-row")!,
      ).getByRole("button", { name: "Сбросить к default" }),
    );
    expect((screen.getByLabelText("LIB_ENV") as HTMLInputElement).value).toBe(
      "default",
    );
  });

  it("toggles a package scenario from the library general tab", async () => {
    const view = structuredClone(managed);
    objectValue(view.applicationPackages["library:sdku@1.0.0"]).userScenarios =
      [
        {
          id: "demo",
          title: "Демонстрационный проект",
          description: "Создать учебный проект",
          setting: "demo_enabled",
        },
      ];
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
    await userEvent.click(
      screen.getByRole("button", { name: "Общие параметры" }),
    );
    expect(
      screen.queryByRole("checkbox", { name: "Демонстрационный проект" }),
    ).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Общее" }));
    const overview = screen
      .getByText("Экземпляр библиотеки")
      .closest("section")!;
    const checkbox = within(overview).getByRole<HTMLInputElement>("checkbox", {
      name: "Демонстрационный проект",
    });
    expect(checkbox.checked).toBe(false);
    await userEvent.click(checkbox);
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride",
      property: "parameters",
      setting: "demo_enabled",
      value: true,
    });
    expect(checkbox.checked).toBe(true);
    expect(
      within(overview).queryByRole("button", {
        name: "Сбросить «Демонстрационный проект»",
      }),
    ).toBeNull();
    await userEvent.click(checkbox);
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride",
      property: "parameters",
      setting: "demo_enabled",
      value: false,
    });
    expect(checkbox.checked).toBe(false);
  });
  it("retains application package ENV declarations while common defaults await Core verification", async () => {
    const view = structuredClone(managed);
    objectValue(
      view.applicationPackages["library:sdku@1.0.0"].definition,
    ).defaults = { environment: { LIBRARY_ONLY: "common" } };
    objectValue(
      objectValue(
        view.applicationPackages["application:gateway@1.0.0"].definition,
      ).defaults,
    ).environment = { PACKAGE_ENV: "{{ application_instance_id }}" };
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await selectSlot();
    await userEvent.click(screen.getByRole("button", { name: "Запуск" }));
    expect(
      (screen.getByLabelText("PACKAGE_ENV") as HTMLInputElement).value,
    ).toBe("{{ application_instance_id }}");
    expect(
      screen.getByText(/ENV показывают исходные defaults пакета/),
    ).toBeTruthy();
    expect(screen.queryByLabelText("LIBRARY_ONLY")).toBeNull();
    expect(calls).toEqual([]);
  });
  it("adds Startup ENV from the instance header and stages automatically typed values", async () => {
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} />);
    await selectSlot();
    expect(
      screen.queryByRole("button", { name: "Добавить параметр" }),
    ).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Запуск" }));
    const add = screen.getByRole("button", {
      name: "Добавить параметр",
    });
    expect(
      add.closest("header")?.contains(
        screen.getByRole("button", {
          name: "Сбросить настройки",
        }),
      ),
    ).toBe(true);
    expect(
      screen.queryByRole("button", {
        name: "Добавить параметр · Переменные окружения (ENV)",
      }),
    ).toBeNull();
    await userEvent.click(add);
    await userEvent.type(screen.getByLabelText("Имя параметра"), "WORKERS");
    await userEvent.click(screen.getByRole("button", { name: "Добавить" }));
    const input = screen.getByLabelText("WORKERS", { exact: true });
    await userEvent.type(input, "3");
    const row = within(input.closest(".application-value-row")!);
    expect(row.queryByText("Дополнительно")).toBeNull();
    await userEvent.click(row.getByRole("button", { name: "В черновик" }));
    expect(calls.at(-1)).toMatchObject({
      operation: "SetApplicationLibraryOverride",
      setting: "environment",
      value: { WORKERS: 3 },
    });
    await userEvent.click(
      within(
        screen
          .getByLabelText("WORKERS", { exact: true })
          .closest(".application-value-row")!,
      ).getByRole("button", { name: "Сбросить к default" }),
    );
    expect(screen.queryByLabelText("WORKERS", { exact: true })).toBeNull();
  });
  it("edits the library runtime directory and resets it without an app override", async () => {
    const user = userEvent.setup();
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} />);
    await user.click(screen.getByRole("button", { name: /^sdku/ }));
    const field = screen.getByLabelText("Каталог библиотеки");
    await user.type(field, "/data/scada/sdku");
    await user.tab();
    expect(calls.at(-1)).toMatchObject({
      operation: "UpdateApplicationLibraryDeployment",
      deploymentId: "sdku",
      entity: { runtime_directory: "/data/scada/sdku" },
    });
    await user.click(screen.getByRole("button", { name: "По умолчанию" }));
    expect(calls.at(-1)).toMatchObject({ entity: { runtime_directory: "" } });
    expect(
      applicationDraft(managed, calls).libraries.sdku.runtime_directory,
    ).toBe("");
  });

  it("resets common overrides at library scope without creating a slot", async () => {
    const view = structuredClone(managed);
    objectValue(
      view.applicationPackages["library:sdku@1.0.0"].definition,
    ).defaults = { environment: { COMMON: "package" } };
    view.applicationLibraries.sdku.overrides = {
      environment: { COMMON: "site" },
    };
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
    await userEvent.click(
      screen.getByRole("button", { name: "Общие параметры" }),
    );
    expect((screen.getByLabelText("COMMON") as HTMLInputElement).value).toBe(
      "site",
    );
    await userEvent.click(
      within(
        screen
          .getByLabelText("COMMON")
          .closest(".application-field, .application-value-row") as HTMLElement,
      ).getByRole("button", { name: "Сбросить к default" }),
    );
    expect((screen.getByLabelText("COMMON") as HTMLInputElement).value).toBe(
      "package",
    );
    expect(calls.at(-1)).toMatchObject({
      operation: "RemoveApplicationLibraryOverride",
      entityId: "",
      setting: "environment",
    });
    const draft = applicationDraft(view, calls);
    expect(objectValue(draft.libraries.sdku.applications)[""]).toBeUndefined();
  });

  it("uses the Core inherited baseline and marks it stale after instance reset", async () => {
    const view = structuredClone(managed);
    objectValue(
      view.applicationPackages["library:sdku@1.0.0"].definition,
    ).defaults = { environment: { COMMON: "package" } };
    objectValue(
      objectValue(
        objectValue(view.applicationLibraries.sdku.applications).gateway,
      ).overrides,
    ).environment = { COMMON: "instance" };
    const snapshotData = {
      projectRevision: "revision",
      applicationLibraries: {
        libraries: {
          sdku: {
            instances: {
              gateway: {
                slotId: "gateway",
                placements: {
                  node1: {
                    environment: {
                      COMMON: "core-instance",
                      ONLY_INHERITED: "core-effective",
                      CORE_ONLY: false,
                    },
                    inherited: {
                      environment: {
                        COMMON: "site",
                        ONLY_INHERITED: "from-core",
                      },
                    },
                  },
                  node2: {
                    inherited: {
                      environment: { ONLY_INHERITED: "second-host" },
                    },
                  },
                },
              },
            },
          },
        },
      },
    };
    const snapshot = snapshotData as unknown as OpenResult["snapshot"];
    const calls: ApplicationIntent[] = [];
    const rendered = render(
      <Harness calls={calls} view={view} snapshot={snapshot} />,
    );
    await selectSlot();
    await userEvent.click(screen.getByRole("button", { name: "Запуск" }));
    expect((screen.getByLabelText("COMMON") as HTMLInputElement).value).toBe(
      "core-instance",
    );
    expect(
      (screen.getByLabelText("ONLY_INHERITED") as HTMLInputElement).value,
    ).toBe("core-effective");
    expect((screen.getByLabelText("CORE_ONLY") as HTMLInputElement).value).toBe(
      "false",
    );
    await userEvent.click(screen.getByLabelText("COMMON"));
    expect((screen.getByLabelText("COMMON") as HTMLInputElement).value).toBe(
      "instance",
    );
    await userEvent.tab();
    expect((screen.getByLabelText("COMMON") as HTMLInputElement).value).toBe(
      "core-instance",
    );
    expect(calls).toEqual([]);
    await userEvent.selectOptions(
      screen.getByLabelText("Наследуемые значения для сервера"),
      "node2",
    );
    expect(
      (screen.getByLabelText("ONLY_INHERITED") as HTMLInputElement).value,
    ).toBe("second-host");
    Object.assign(
      snapshotData.applicationLibraries.libraries.sdku.instances.gateway,
      {
        placements: {
          node3: { inherited: { environment: { ONLY_INHERITED: "new-host" } } },
          node4: {
            inherited: { environment: { ONLY_INHERITED: "another-host" } },
          },
        },
      },
    );
    rendered.rerender(
      <Harness
        calls={calls}
        view={view}
        snapshot={snapshotData as unknown as OpenResult["snapshot"]}
      />,
    );
    expect(
      (
        screen.getByLabelText(
          "Наследуемые значения для сервера",
        ) as HTMLSelectElement
      ).value,
    ).toBe("node3");
    expect(
      (screen.getByLabelText("ONLY_INHERITED") as HTMLInputElement).value,
    ).toBe("new-host");
    await userEvent.click(
      within(
        screen
          .getByLabelText("COMMON")
          .closest(".application-value-row") as HTMLElement,
      ).getByRole("button", { name: "Сбросить к default" }),
    );
    expect(calls.at(-1)).toMatchObject({
      operation: "RemoveApplicationLibraryOverride",
      entityId: "gateway",
      setting: "environment",
    });
    expect(
      screen.getByText(/Унаследованные значения требуют проверки/),
    ).toBeTruthy();
    expect(screen.queryByLabelText("ONLY_INHERITED")).toBeNull();
  });
  it("shows library and host port sources even without application defaults or instance overrides", async () => {
    const view = structuredClone(managed);
    delete objectValue(
      objectValue(
        view.applicationPackages["application:gateway@1.0.0"].definition,
      ).defaults,
    ).ports;
    delete objectValue(
      objectValue(
        objectValue(view.applicationLibraries.sdku.applications).gateway,
      ).overrides,
    ).ports;
    objectValue(
      objectValue(view.applicationPackages["library:sdku@1.0.0"].definition)
        .slots,
    ).gateway = {
      applicationRef: "gateway@1.0.0",
      overrides: { ports: { http: { published: 10102, container: 8080 } } },
    };
    objectValue(view.applicationPlacements.node1.sdku).overrides = {
      ports: { http: { published: 3333 } },
    };
    const snapshot = {
      projectRevision: "verified-revision",
      applicationLibraries: {
        libraries: {
          sdku: {
            instances: {
              "gateway-sdku": {
                slotId: "gateway",
                placements: {
                  node1: {
                    ports: { http: { published: 3333, container: 8080 } },
                  },
                },
              },
            },
          },
        },
      },
    } as unknown as OpenResult["snapshot"];
    render(<Harness calls={[]} view={view} snapshot={snapshot} />);
    await selectSlot();
    await userEvent.click(screen.getByText("Источники настроек портов"));
    expect(screen.getByText("10102 → 8080")).toBeTruthy();

    expect(screen.getByText("Пакет библиотеки · gateway")).toBeTruthy();
    expect(screen.getByText("Размещение · node1")).toBeTruthy();
    expect(screen.getByText(/Core · node1 · verified-revision/)).toBeTruthy();
    expect(screen.getByText("3333 → —")).toBeTruthy();
    expect(screen.getByText("3333 → 8080")).toBeTruthy();
  });
  it("displays the Core instance identity without inventing a name or enabling rename", async () => {
    const snapshot = {
      applicationLibraries: {
        libraries: {
          sdku: { instances: { "core-gateway-name": { slotId: "gateway" } } },
        },
      },
    } as unknown as OpenResult["snapshot"];
    render(<Harness calls={[]} snapshot={snapshot} />);
    await selectSlot();
    expect(screen.getByText("core-gateway-name")).toBeTruthy();
    expect(
      screen.queryByRole("textbox", { name: /Имя экземпляра/ }),
    ).toBeNull();
  });
  it("keeps General focused and moves configuration parameters to Startup", async () => {
    render(<Harness calls={[]} />);
    await selectSlot();
    expect(
      screen.getByRole("heading", { name: "Проверка готовности" }),
    ).toBeTruthy();
    expect(
      screen.queryByRole("heading", { name: "Параметры приложения" }),
    ).toBeNull();
    expect(screen.queryByLabelText("PASSWORD", { exact: true })).toBeNull();
    expect(screen.getByLabelText("Порт хоста")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Порты" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Подключения" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Параметры" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Запуск" }));
    expect(
      screen.getByRole("heading", { name: "Настройки конфигурации" }),
    ).toBeTruthy();
    expect(screen.getByLabelText("PASSWORD", { exact: true })).toBeTruthy();
  });
  it("hides empty configuration settings while keeping ENV on Startup", async () => {
    const view = structuredClone(managed);
    delete objectValue(
      objectValue(
        objectValue(view.applicationLibraries.sdku.applications).gateway,
      ).overrides,
    ).parameters;
    render(<Harness calls={[]} view={view} />);
    await selectSlot();
    await userEvent.click(screen.getByRole("button", { name: "Запуск" }));
    expect(
      screen.queryByRole("heading", { name: "Настройки конфигурации" }),
    ).toBeNull();
    expect(
      screen.getByRole("heading", { name: "Переменные окружения (ENV)" }),
    ).toBeTruthy();
  });
  it("shows configuration settings declared only by the package", async () => {
    const view = structuredClone(managed);
    delete objectValue(
      objectValue(
        objectValue(view.applicationLibraries.sdku.applications).gateway,
      ).overrides,
    ).parameters;
    objectValue(
      objectValue(
        view.applicationPackages["application:gateway@1.0.0"].definition,
      ).defaults,
    ).parameters = { request_timeout: 30 };
    render(<Harness calls={[]} view={view} />);
    await selectSlot();
    await userEvent.click(screen.getByRole("button", { name: "Запуск" }));
    expect(
      (
        screen.getByLabelText("request_timeout", {
          exact: true,
        }) as HTMLInputElement
      ).value,
    ).toBe("30");
  });
  it("saves configuration parameters through their existing setting, without changing ENV", async () => {
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} />);
    await selectSlot();
    await userEvent.click(screen.getByRole("button", { name: "Запуск" }));
    const input = screen.getByLabelText("PASSWORD", { exact: true });
    await userEvent.clear(input);
    await userEvent.type(input, "user-owned-updated");
    await userEvent.click(
      within(input.closest(".application-field")!).getByRole("button", {
        name: "В черновик",
      }),
    );
    expect(calls).toEqual([
      expect.objectContaining({
        operation: "SetApplicationLibraryOverride",
        setting: "parameters",
        value: { PASSWORD: "user-owned-updated" },
      }),
    ]);
  });
  it("reuses public descriptors across libraries and refreshes them for a new saved revision", async () => {
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute("open", "");
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute("open");
    };
    const view = structuredClone(managed);
    Object.assign(view.applicationLibraries, {
      cspa: structuredClone(view.applicationLibraries.sdku),
    });
    let revision = "revision";
    const load = vi.fn(async (): Promise<RuntimeSecretDescriptorOperation> => ({
      status: "READY",
      projectRevision: revision,
      descriptorSetFingerprint: "fingerprint",
      applicationInputs: ["sdku", "cspa"].map((lib) => ({
        requirementRef: lib,
        purpose: "APPLICATION_SECRET",
        sourceRef: lib,
        displayLabel: lib + " input",
        providerDeployment: null,
        applicationLibraries: [lib],
        hosts: ["node1"],
        operations: [
          "APPLICATION_LIBRARIES_APPLY",
          "APPLICATION_LIBRARIES_VERIFY",
        ],
      })),
    }));
    const save = vi.fn().mockResolvedValue(undefined);
    const snapshotForRevision = () =>
      ({
        projectRevision: revision,
        applicationLibraries: {
          libraries: Object.fromEntries(
            ["sdku", "cspa"].map((lib) => [
              lib,
              {
                instances: {
                  gateway: {
                    slotId: "gateway",
                    placements: {},
                    credentialRequirements: {
                      postgres: {
                        credentials: {
                          password: {
                            source: { kind: "runtime_secret_ref", ref: lib },
                          },
                        },
                      },
                    },
                  },
                },
              },
            ]),
          ),
        },
      }) as unknown as OpenResult["snapshot"];
    let present = false;
    const availability = vi.fn(
      async (): Promise<RuntimeSecretDescriptorOperation> => ({
        status: "READY",
        projectRevision: revision,
        descriptorSetFingerprint: "fingerprint",
        applicationSecretAvailability: { sdku: present, cspa: present },
      }),
    );
    const props = {
      snapshot: snapshotForRevision(),
      intents: [],
      busy: false,
      draftActive: false,
      onAppend: vi.fn(),
      onAmend: vi.fn(),
      onReview: vi.fn(),
      onInstallation: vi.fn(),
      onDirtyChange: vi.fn(),
      onImport: vi.fn(),
      loadSecrets: load,
      saveSecrets: save,
      loadSecretAvailability: availability,
    };
    const rendered = render(<ApplicationsPage {...props} managed={view} />);
    for (const lib of ["sdku", "cspa"]) {
      const group = screen
        .getByText(lib, { exact: true })
        .closest("button")!.parentElement!;
      await userEvent.click(
        within(group).getByRole("button", { name: "↳ gateway" }),
      );
      await userEvent.click(screen.getByRole("button", { name: "Секреты" }));
      expect(
        screen.queryByRole("button", {
          name: "Секреты: " + lib + " / gateway",
        }),
      ).toBeNull();
      await userEvent.type(
        await screen.findByLabelText("postgres: Пароль"),
        "synthetic-only",
      );
      await userEvent.click(
        screen.getByRole("button", {
          name: "Сохранить в сессии: postgres: Пароль",
        }),
      );
    }
    expect(load).toHaveBeenCalledTimes(1);
    expect(save.mock.calls.map(([input]) => input.applicationLibrary)).toEqual([
      "sdku",
      "cspa",
    ]);
    await screen.findByText("Секрет не задан");
    expect(screen.getByText("Секрет не задан").closest("h3")).toBeTruthy();
    expect(screen.getByText("Секрет не задан").closest("table")).toBeNull();
    present = true;
    fireEvent(window, new Event("focus"));
    await screen.findByText("Секрет задан");
    present = false;
    fireEvent(window, new Event("focus"));
    await screen.findByText("Секрет не задан");
    expect(load).toHaveBeenCalledTimes(1);
    let resolveOld!: (value: RuntimeSecretDescriptorOperation) => void;
    const oldRevision = revision;
    const beforeOldRequest = availability.mock.calls.length;
    availability.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveOld = resolve;
        }),
    );
    fireEvent(window, new Event("focus"));
    await waitFor(() =>
      expect(availability.mock.calls.length).toBe(beforeOldRequest + 1),
    );
    revision = "new-revision";
    rendered.rerender(
      <ApplicationsPage
        {...props}
        snapshot={snapshotForRevision()}
        managed={Object.assign(structuredClone(view), {
          projectRevision: revision,
        })}
      />,
    );
    expect(screen.queryByText("Секрет задан")).toBeNull();
    resolveOld({
      status: "READY",
      projectRevision: oldRevision,
      descriptorSetFingerprint: "fingerprint",
      applicationSecretAvailability: { sdku: true, cspa: true },
    });
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    await screen.findByText("Секрет не задан");
    expect(screen.queryByText("Секрет задан")).toBeNull();
    const descriptors = await load.mock.results.at(-1)!.value;
    let resolveOldDescriptors!: (
      value: RuntimeSecretDescriptorOperation,
    ) => void;
    load.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveOldDescriptors = resolve;
        }),
    );
    const contextView = (executionContextKey: string) => (
      <ApplicationsPage
        {...props}
        executionContextKey={executionContextKey}
        snapshot={snapshotForRevision()}
        managed={Object.assign(structuredClone(view), {
          projectRevision: revision,
        })}
      />
    );
    rendered.rerender(contextView("node2/runtime2/READY"));
    await waitFor(() => expect(load).toHaveBeenCalledTimes(3));
    await userEvent.type(
      screen.getByLabelText("postgres: Пароль"),
      "discard-on-context-change",
    );
    rendered.rerender(contextView("node3/runtime3/READY"));
    expect(
      (screen.getByLabelText("postgres: Пароль") as HTMLInputElement).value,
    ).toBe("");
    await waitFor(() => expect(load).toHaveBeenCalledTimes(4));
    await screen.findByText("Секрет не задан");
    resolveOldDescriptors({
      ...descriptors,
      descriptorSetFingerprint: "old-runtime-fingerprint",
    });
    const beforeRefresh = availability.mock.calls.length;
    fireEvent(window, new Event("focus"));
    await waitFor(() =>
      expect(availability.mock.calls.length).toBeGreaterThan(beforeRefresh),
    );
    await screen.findByText("Секрет не задан");
    await userEvent.type(
      screen.getByLabelText("postgres: Пароль"),
      "synthetic-new-context",
    );
    await userEvent.click(
      screen.getByRole("button", {
        name: "Сохранить в сессии: postgres: Пароль",
      }),
    );
    expect(load).toHaveBeenCalledTimes(4);
    expect(save.mock.calls.at(-1)![0].descriptorSetFingerprint).toBe(
      "fingerprint",
    );
  });
  it("stages all unique connections with creation before the connections tab opens", async () => {
    const view = structuredClone(managed);
    Object.assign(view.deployments, {
      pg: { serviceType: "postgresql" },
      k1: { serviceType: "kafka" },
      k2: { serviceType: "kafka" },
    });
    Object.assign(view, {
      endpointGroups: { apps: {} },
      pki: { tlsProfiles: { server: {} } },
    });
    Object.assign(view.applicationPackages["library:sdku@1.0.0"].definition, {
      shared_secrets: {
        cert: { source: { kind: "pki_credential", binding: "tls" } },
      },
    });
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Добавить библиотеку" }),
    );
    await userEvent.selectOptions(screen.getByLabelText("Пакет"), "sdku@1.0.0");
    await userEvent.type(screen.getByLabelText("ID библиотеки"), "-new");
    await userEvent.selectOptions(
      screen.getByLabelText("Docker runtime"),
      "docker",
    );
    await userEvent.click(screen.getByRole("button", { name: "В черновик" }));
    const bindings = {
      db: { deploymentRef: "pg" },
      tls: { profileRef: "server" },
      endpoint: { endpointGroupRef: "apps" },
    };
    expect(calls).toHaveLength(1);
    expect(calls[0].entity?.bindings).toEqual(bindings);
    await userEvent.click(screen.getByRole("button", { name: "Подключения" }));
    expect(screen.getByLabelText("Подключение db")).toHaveProperty("value", "pg");
    expect(screen.getByLabelText("Подключение messaging")).toHaveProperty(
      "value",
      "",
    );
    await userEvent.selectOptions(
      screen.getByLabelText("Подключение messaging"),
      "k2",
    );
    expect(calls.at(-1)?.entity?.bindings).toEqual({
      ...bindings,
      messaging: { deploymentRef: "k2" },
    });
    await userEvent.click(
      within(screen.getByLabelText("Подключение db").closest("tr")!).getByText(
        "Сбросить",
      ),
    );
    expect(screen.getByLabelText("Подключение db")).toHaveProperty("value", "");
    await userEvent.click(screen.getByRole("button", { name: "Общее" }));
    await userEvent.click(screen.getByRole("button", { name: "Подключения" }));
    expect(screen.getByLabelText("Подключение db")).toHaveProperty("value", "");
  });
  it("defaults a new library ID from its package without replacing a custom ID", async () => {
    render(<Harness calls={[]} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Добавить библиотеку" }),
    );
    await userEvent.selectOptions(screen.getByLabelText("Пакет"), "sdku@1.0.0");
    expect(
      (screen.getByLabelText("ID библиотеки") as HTMLInputElement).value,
    ).toBe("sdku");
    await userEvent.clear(screen.getByLabelText("ID библиотеки"));
    await userEvent.type(screen.getByLabelText("ID библиотеки"), "custom");
    await userEvent.selectOptions(screen.getByLabelText("Пакет"), "sdku@1.0.0");
    expect(
      (screen.getByLabelText("ID библиотеки") as HTMLInputElement).value,
    ).toBe("custom");
    await userEvent.click(
      screen.getByRole("button", { name: "Сбросить ID к имени библиотеки" }),
    );
    expect(
      (screen.getByLabelText("ID библиотеки") as HTMLInputElement).value,
    ).toBe("sdku");
  });
  it.each([true, false])(
    "clears only accepted create form dirty state (accepted=%s)",
    async (accept) => {
      const calls: ApplicationIntent[] = [],
        dirty = vi.fn();
      render(<Harness calls={calls} dirty={dirty} accept={accept} />);
      await userEvent.click(
        screen.getByRole("button", { name: "Добавить библиотеку" }),
      );
      await userEvent.type(screen.getByLabelText("ID библиотеки"), "newlib");
      await userEvent.selectOptions(
        screen.getByLabelText("Пакет"),
        "sdku@1.0.0",
      );
      await userEvent.selectOptions(
        screen.getByLabelText("Docker runtime"),
        "docker",
      );
      await userEvent.click(screen.getByRole("button", { name: "В черновик" }));
      const review = screen.getByRole("button", {
        name: "Показать изменения проекта",
      }) as HTMLButtonElement;
      expect(review.disabled).toBe(!accept);
      expect(dirty).toHaveBeenLastCalledWith(!accept);
      if (!accept)
        expect(
          (screen.getByLabelText("ID библиотеки") as HTMLInputElement).value,
        ).toBe("newlib");
      else {
        expect(calls[0].operation).toBe("CreateApplicationLibraryDeployment");
        expect(calls[0].entity?.applications).toEqual({ gateway: {} });
      }
    },
  );
  it("creates an explicit empty selection when application packages are not imported yet", async () => {
    const view = structuredClone(managed);
    delete view.applicationPackages["application:gateway@1.0.0"];
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} view={view} />);
    await userEvent.click(
      screen.getByRole("button", { name: "Добавить библиотеку" }),
    );
    await userEvent.selectOptions(screen.getByLabelText("Пакет"), "sdku@1.0.0");
    await userEvent.type(screen.getByLabelText("ID библиотеки"), "-new");
    await userEvent.selectOptions(
      screen.getByLabelText("Docker runtime"),
      "docker",
    );
    await userEvent.click(screen.getByRole("button", { name: "В черновик" }));
    expect(calls[0].entity?.applications).toEqual({});
  });
  it("opens package defaults without commands, saves image override and removes it on reset", async () => {
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} />);
    await selectSlot();
    expect(calls).toHaveLength(0);
    const image = screen.getByLabelText("Образ контейнера");
    expect((image as HTMLInputElement).value).toBe("approved/gateway:1");
    await userEvent.click(
      screen.getByRole("button", { name: "Переопределить: Образ контейнера" }),
    );
    await userEvent.clear(image);
    await userEvent.type(image, "approved/gateway:2");
    await userEvent.click(
      within(image.closest(".application-field")!).getByRole("button", {
        name: "В черновик",
      }),
    );
    expect(calls[0]).toMatchObject({
      operation: "SetApplicationLibraryOverride",
      entityId: "gateway",
      setting: "image",
      value: "approved/gateway:2",
    });
    await userEvent.click(
      within(image.closest(".application-field")!).getByRole("button", {
        name: "Сбросить к default",
      }),
    );
    expect(calls[1].operation).toBe("RemoveApplicationLibraryOverride");
    expect(
      (screen.getByLabelText("Образ контейнера") as HTMLInputElement).value,
    ).toBe("approved/gateway:1");
  });
  it("changes only host port and reset does not copy container default into authored mapping", async () => {
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} />);
    await selectSlot();

    const host = screen.getByLabelText("Порт хоста");
    expect((host as HTMLInputElement).value).toBe("28480");
    expect(
      (screen.getByLabelText("Порт контейнера") as HTMLInputElement).value,
    ).toBe("8080");
    await userEvent.clear(host);
    await userEvent.type(host, "28481");
    await userEvent.click(
      within(host.closest(".application-field")!).getByRole("button", {
        name: "В черновик",
      }),
    );
    expect(calls[0]).toMatchObject({
      property: "ports",
      setting: "http",
      value: { published: 28481 },
    });
    await userEvent.click(
      within(host.closest(".application-field")!).getByRole("button", {
        name: "Сбросить к default",
      }),
    );
    expect(calls[1]).toMatchObject({
      operation: "RemoveApplicationLibraryOverride",
      property: "ports",
      setting: "http",
    });
    expect(calls[1]).not.toHaveProperty("value");
  });
  it("preserves another local port input when saving one field", async () => {
    const calls: ApplicationIntent[] = [];
    render(<Harness calls={calls} />);
    await selectSlot();

    const container = screen.getByLabelText("Порт контейнера"),
      host = screen.getByLabelText("Порт хоста");
    await userEvent.click(
      screen.getByRole("button", { name: "Переопределить: Порт контейнера" }),
    );
    await userEvent.clear(container);
    await userEvent.type(container, "8081");
    await userEvent.clear(host);
    await userEvent.type(host, "30000");
    await userEvent.click(
      within(host.closest(".application-field")!).getByRole("button", {
        name: "В черновик",
      }),
    );
    expect((container as HTMLInputElement).value).toBe("8081");
    expect(screen.getByRole("status").textContent).toContain("Есть ввод");
  });
  it("shows every declared connection and rejects literal password entry in typed source controls", async () => {
    render(<Harness calls={[]} />);
    await selectSlot();
    await userEvent.click(screen.getByRole("button", { name: "Секреты" }));
    expect(screen.getByRole("heading", { name: "postgres" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "kafka" })).toBeNull();
    const password = screen.getByRole("group", { name: "Пароль" });
    expect(
      within(password).queryByRole("option", { name: "Имя пользователя" }),
    ).toBeNull();
    expect(
      within(password).getByRole("option", {
        name: "Существующий Vault secret",
      }),
    ).toBeTruthy();
  });
  it("keeps authored opaque fields and isolates deployments in local draft projection", () => {
    const original = structuredClone(managed);
    const result = applicationDraft(managed, [
      {
        operation: "SetApplicationLibraryOverride",
        deploymentId: "sdku",
        entityId: "gateway",
        setting: "image",
        value: "next",
      },
    ]);
    expect(result.libraries.sdku.applications).toMatchObject({
      gateway: {
        overrides: {
          parameters: { PASSWORD: "user-owned-parameter" },
          ports: { http: { published: 28480 } },
          image: "next",
        },
      },
    });
    expect(managed).toEqual(original);
  });
});

it("deletes an application instance, permits adding it back, then removes a placed library", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const calls: ApplicationIntent[] = [];
  render(<Harness calls={calls} />);
  await selectSlot();
  await userEvent.click(
    screen.getByRole("button", { name: "Удалить приложение" }),
  );
  expect(calls.at(-1)?.operation).toBe("RemoveApplicationLibrarySlot");
  expect(screen.queryByRole("button", { name: "↳ gateway" })).toBeNull();
  await userEvent.selectOptions(
    screen.getByLabelText("Добавить приложение"),
    "gateway",
  );
  expect(calls.at(-1)).toMatchObject({
    operation: "SetApplicationLibrarySlot",
    entityId: "gateway",
    entity: {},
  });
  expect(screen.getByRole("button", { name: "↳ gateway" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: /^sdku$/ }));
  await userEvent.click(
    screen.getByRole("button", { name: "Удалить библиотеку" }),
  );
  expect(calls.at(-1)?.operation).toBe(
    "DeleteApplicationLibraryWithPlacements",
  );
  expect(screen.queryByRole("button", { name: /^sdku/ })).toBeNull();
  expect(
    applicationDraft(managed, calls).placements.node1.sdku,
  ).toBeUndefined();
  confirm.mockRestore();
});

it("offers declared SSO without a Core snapshot and saves the library endpoint separately", async () => {
  const view = structuredClone(managed);
  objectValue(
    view.applicationPackages["library:sdku@1.0.0"].definition,
  ).provided_connections = { sso: { provider: "keycloak" } };
  objectValue(
    view.applicationPackages["library:sdku@1.0.0"].definition,
  ).connections = { sso: { library_binding: "sso" } };
  view.endpointGroups = {
    apps: {
      endpointGroupId: "apps",
      domain: "apps.example.test",
      wildcard: false,
    },
  } as typeof view.endpointGroups;
  const calls: ApplicationIntent[] = [];
  render(<Harness calls={calls} view={view} />);
  await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
  await userEvent.click(screen.getByRole("button", { name: "Подключения" }));
  expect(screen.getByLabelText("Тип подключения sso")).toHaveProperty(
    "disabled",
    true,
  );
  expect(screen.getByLabelText("Тип подключения sso")).toHaveProperty(
    "value",
    "providedConnectionRef",
  );
  expect(screen.getByRole("option", { name: "sdku/sso" })).toBeTruthy();
  expect(screen.getByLabelText("Подключение sso")).toHaveProperty("value", "sdku/sso");
  const select = screen.getByLabelText("Подключение Endpoint библиотеки");
  expect(select).toHaveProperty("value", "apps");
  expect(calls).toHaveLength(1);
  expect(applicationDraft(view, calls).libraryEndpointGroups.sdku).toBe("apps");
  expect(applicationDraft(view, calls).libraries.sdku.bindings).toMatchObject({
    endpoint: { endpointGroupRef: "apps" },
  });
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Показать изменения проекта",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  expect(applicationDraft(view, calls).libraries.sdku.applications).toEqual(
    view.applicationLibraries.sdku.applications,
  );
});

it("keeps the selected instance when deletion is not acknowledged", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const calls: ApplicationIntent[] = [];
  render(<Harness calls={calls} accept={false} />);
  await selectSlot();
  await userEvent.click(
    screen.getByRole("button", { name: "Удалить приложение" }),
  );
  expect(screen.getByRole("button", { name: "↳ gateway" })).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Удалить приложение" }),
  ).toBeTruthy();
  expect(calls).toEqual([]);
  confirm.mockRestore();
});

it("shows inherited resources immediately and saves only explicit overrides", async () => {
  const view = structuredClone(managed);
  Object.assign(view.deployments, {
    pg: { serviceType: "postgresql" },
    kafka: { serviceType: "kafka" },
    redis: { serviceType: "redis" },
  });
  view.applicationLibraries.sdku.bindings = {
    database: { deploymentRef: "pg" },
    messaging: { deploymentRef: "kafka" },
    cache: { deploymentRef: "redis" },
  };
  objectValue(
    view.applicationPackages["library:sdku@1.0.0"].definition,
  ).resource_defaults = {
    redis: { keys: { metadata: { name: "sdku-meta" } } },
    postgresql: {
      databases: {
        "keycloak-db": { name: "keycloak" },
        "audit-db": { name: "szi_audit" },
      },
    },
  };
  objectValue(view.applicationLibraries.sdku).resource_defaults = {
    kafka: { topics: { events: { name: "sdku.events" } } },
  };
  const calls: ApplicationIntent[] = [];
  render(<Harness calls={calls} view={view} />);
  await userEvent.click(screen.getByRole("button", { name: /^sdku/ }));
  await userEvent.click(
    screen.getByRole("button", { name: "Ресурсы и секреты" }),
  );
  expect(screen.getByText("keycloak")).toBeTruthy();
  expect(screen.getByText("szi_audit")).toBeTruthy();
  expect(screen.getByText("sdku.events")).toBeTruthy();
  expect(screen.getByText("sdku-meta")).toBeTruthy();
  expect(screen.queryByText("Ресурсы библиотеки не заданы.")).toBeNull();
  expect(calls).toEqual([]);
  await userEvent.click(
    within(screen.getByRole("row", { name: /keycloak-db/ })).getByRole(
      "button",
      { name: "Настроить" },
    ),
  );
  await userEvent.type(
    screen.getByLabelText("Имя БД / схемы"),
    "custom_keycloak",
  );
  await userEvent.click(screen.getByRole("button", { name: "В черновик" }));
  expect(calls.at(-1)).toMatchObject({
    operation: "UpdateApplicationLibraryDeployment",
    entity: {
      resources: {
        "keycloak-db": {
          kind: "postgresql.database",
          binding: "database",
          mode: "managed",
          parameters: { name: "custom_keycloak" },
        },
      },
    },
  });
  expect(
    objectValue(calls.at(-1)?.entity?.resources)["audit-db"],
  ).toBeUndefined();
});
