import { dereference, validate, type Schema } from "@cfworker/json-schema";
import commands from "../../contracts/project-edit/v1alpha10/schema.json";
import priority from "../../contracts/project-edit/v1alpha13/schema.json";
import desired from "../../contracts/project/v2alpha1/desired-state.schema.json";
import libraries from "../../contracts/application-libraries/v1alpha1/deployments.schema.json";
import membership from "../../contracts/application-libraries/v1alpha1/membership.schema.json";
import settings from "../../contracts/application-libraries/v1alpha1/settings.schema.json";
import provided from "../../contracts/application-libraries/v1alpha1/provided-connections.schema.json";
import { applicationDraft, isApplicationIntent } from "./application-draft";
import type { OpenResult } from "./backend";
import type { StructuralIntent } from "./App";

// Only bundled contracts are registered. No remote resolution or generated JS.
const registry: Record<string, Schema | boolean> = Object.create(null);
for (const schema of [
  commands,
  priority,
  desired,
  libraries,
  membership,
  settings,
  provided,
])
  dereference(schema as Schema, registry);

// Intent fields precede the backend-owned command envelope and revision.
const inputs = new Map<string, string>();
for (const schema of [commands, priority]) {
  for (const [name, definition] of Object.entries(schema.$defs)) {
    if (!("allOf" in definition)) continue;
    const fields = definition.allOf[1]?.properties?.operation as
      { enum?: string[]; const?: string } | undefined;
    if (!fields) continue;
    for (const operation of fields.enum ?? (fields.const ? [fields.const] : []))
      inputs.set(operation, schema.$id + "#/$defs/" + name + "/allOf/1");
  }
}

const reasons: Record<string, string> = {
  required: "отсутствует обязательное поле",
  type: "неверный тип значения",
  additionalProperties: "недопустимое поле",
  false: "недопустимое поле",
  pattern: "неверный формат",
  enum: "выберите допустимое значение",
  minimum: "значение меньше минимума",
  maximum: "значение больше максимума",
  minLength: "слишком короткое значение",
  maxLength: "слишком длинное значение",
  uniqueItems: "повторяющиеся элементы",
};

function atPointer(value: unknown, path: string) {
  for (const part of path.split("/").slice(1)) {
    if (!value || typeof value !== "object") return undefined;
    value = (value as Record<string, unknown>)[
      part.replaceAll("~1", "/").replaceAll("~0", "~")
    ];
  }
  return value;
}

function check(ref: string, value: unknown, prior?: () => unknown) {
  const errorsFor = (input: unknown) =>
    validate(input, { $ref: ref }, "2020-12", registry, false).errors;
  const errors = errorsFor(value);
  if (!errors.length) return;
  // Permit fixing one field in a project that already has other errors.
  const previous = prior?.();
  const baseline = previous === undefined ? [] : errorsFor(previous);
  const leaves = errors.filter(
    (e) =>
      !["properties", "items", "$ref", "allOf"].includes(e.keyword) &&
      !(
        e.keyword === "additionalProperties" &&
        errors.some((other) =>
          other.instanceLocation.startsWith(e.instanceLocation + "/"),
        )
      ),
  );
  const issue = (leaves.length ? leaves : errors)
    .reverse()
    .find(
      (e) =>
        !baseline.some(
          (old) =>
            old.instanceLocation === e.instanceLocation &&
            old.keywordLocation === e.keywordLocation &&
            JSON.stringify(atPointer(previous, e.instanceLocation)) ===
              JSON.stringify(atPointer(value, e.instanceLocation)),
        ),
    );
  if (!issue) return;
  const path = issue.instanceLocation.slice(1) || "Настройки";
  return (
    path +
    " — " +
    (reasons[issue.keyword] ?? "нарушено правило " + issue.keyword) +
    "."
  );
}

export function draftInputError(
  intent: StructuralIntent,
  managed: OpenResult["managed"],
  intents: StructuralIntent[],
  replace = intents.length,
): string | undefined {
  if (isApplicationIntent(intent)) {
    const id = intent.deploymentId;
    const host = intent.hostId;
    const project = (changes: StructuralIntent[]) => {
      const draft = applicationDraft(
        managed,
        structuredClone(
          changes
            .filter(isApplicationIntent)
            .filter((change) => change.deploymentId === id),
        ),
      );
      const entry = host ? draft.placements[host]?.[id] : draft.libraries[id];
      return entry === undefined ? {} : { [id]: entry };
    };
    const next = intents.slice();
    next[replace] = intent;
    return check(host ? membership.$id : libraries.$id, project(next), () =>
      project(intents),
    );
  }
  // Structured credential references are checked against the pinned service
  // catalog by the credential editor and backend, never as plain text.
  if (
    intent.operation === "SetServiceConfigurationValue" &&
    typeof intent.value === "object"
  )
    return;
  const ref = inputs.get(intent.operation);
  if (!ref) return "Не найдена схема операции редактирования.";
  return check(ref, JSON.parse(JSON.stringify(intent)));
}
