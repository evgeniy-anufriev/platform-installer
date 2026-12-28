import { describe, expect, it } from "vitest";
import { draftInputError } from "./draft-validation";
import type { StructuralIntent } from "./App";
import type { ApplicationIntent } from "./application-draft";

describe("project input contracts", () => {
  const create: ApplicationIntent = {
    operation: "CreateApplicationLibraryDeployment",
    deploymentId: "sdku",
    entity: { libraryRef: "sdku@1.0.0", runtimeRef: "docker" },
  };
  const route = (value: unknown): ApplicationIntent => ({
    operation: "SetApplicationLibraryOverride",
    deploymentId: "sdku",
    entityId: "gateway",
    property: "endpoints",
    setting: "tcp",
    value,
  });
  it("checks composed application values for append and replacement", () => {
    expect(draftInputError(create, undefined, [])).toBeUndefined();
    const off = route({ enabled: false });
    expect(draftInputError(off, undefined, [create])).toBeUndefined();
    for (const port of ["", 0, 65536, 1.5, "8080"])
      expect(
        draftInputError(
          route({ enabled: true, listener: "port-1", public_port: port }),
          undefined,
          [create, off],
          1,
        ),
      ).toContain("tcp/public_port");
    expect(
      draftInputError(route({ enabled: false, listener: "" }), undefined, [
        create,
      ]),
    ).toContain("tcp/listener");
    expect(
      draftInputError(
        route({ enabled: false, extra: "synthetic-private" }),
        undefined,
        [create],
      ),
    ).toMatch(/недопустимое поле/);
    expect(
      draftInputError(
        route({ enabled: true, listener: "port-1", public_port: 65535 }),
        undefined,
        [create, off],
        1,
      ),
    ).toBeUndefined();
    expect(create.entity).not.toHaveProperty("applications");
  });
  it("checks host overrides independently of package settings", () => {
    const port: ApplicationIntent = {
      ...route({ published: 0, container: 8080 }),
      property: "ports",
      hostId: "app1",
      entityId: undefined,
      setting: "web",
    };
    expect(draftInputError(port, undefined, [create])).toContain(
      "web/published",
    );
  });
  it("uses the project edit contracts for all infrastructure forms", () => {
    const invalid: StructuralIntent[] = [
      {
        operation: "CreateServer",
        hostId: "a",
        address: "10.1.1.1",
        desiredHostname: "host",
        type: "infra",
        sshPort: 65536,
      },
      {
        operation: "SetProjectSetting",
        setting: "platform_name_prefix",
        value: "Invalid Prefix",
      },
      { operation: "CreateCertificateAuthority", entityId: "ca", entity: {} },
      {
        operation: "CreateEndpointGroup",
        endpointGroupId: "vip",
        endpointGroup: { address: { domain: "", wildcard: false } },
      },
      {
        operation: "ReconcileHostScopedDeploymentPlacement",
        deploymentId: "ha",
        hosts: [{ hostId: "app", priority: 255 }],
      },
      {
        operation: "SetServiceConfigurationValue",
        deploymentId: "docker",
        setting: "port",
        scope: "MEMBER",
        value: 5,
      },
    ];
    for (const command of invalid)
      expect(
        draftInputError(command, undefined, []),
        command.operation,
      ).toBeTruthy();
    expect(
      draftInputError(
        {
          operation: "ReconcileHostScopedDeploymentPlacement",
          deploymentId: "ha",
          hosts: [{ hostId: "app", priority: 254 }],
        },
        undefined,
        [],
      ),
    ).toBeUndefined();
  });
});
