/*
 * The contract: every schema the adapter, connector, tool-settings and
 * workflow endpoint schema endpoints return renders and submits. The schemas
 * come from the backend sources (scripts/v1-schema-fixtures.mjs); a test per
 * schema shows every field, fills what is blank, and validates and submits
 * each branch the user can reach. The fields each branch shows, with their
 * kinds and required flags, are held in __snapshots__/fields.md:
 * a resolver change that alters any of them fails until the snapshot is
 * reviewed and updated.
 */
import { renderV1 } from "@v1/test";
import fixtures from "@v1/test/fixtures/schemas.fixture.json";
import { describe, expect, it } from "vitest";
import {
  isRecord,
  kindOf,
  resolveSchema,
  submitValues,
  VARIANT_PREFIX,
  withDefaults,
} from "./resolve";
import { SchemaForm } from "./SchemaForm";
import type { FieldSpec, FormValues, JsonSchema, ResolvedForm } from "./types";
import { validate } from "./validate";

type Fixture = Readonly<{
  endpoint: string;
  id: string;
  source: string;
  schema: JsonSchema;
}>;

const ALL = fixtures as unknown as readonly Fixture[];

/** A valid value for a blank field, within its constraints. */
function sample(field: FieldSpec): unknown {
  const first = field.options[0]?.raw;
  switch (field.kind) {
    case "number": {
      const low =
        field.minimum ??
        (field.exclusiveMinimum === undefined
          ? 1
          : field.exclusiveMinimum + (field.multipleOf ?? 1));
      return field.integer ? Math.ceil(low) : low;
    }
    case "boolean":
      return true;
    case "choice":
      return first;
    case "multi-choice":
    case "checkboxes":
      return [first];
    case "tags":
      return Array.from(
        { length: Math.max(1, field.minItems ?? 1) },
        (_, i) => `item-${i}`,
      );
    case "email":
      return "ops@example.com";
    case "url":
      return "https://example.com";
    case "date":
      return "2026-12-09";
    case "time":
      return "09:30";
    case "date-time":
      return "2026-12-09T09:30:00.000Z";
    case "color":
      return "#336699";
    case "file":
      return "data:text/plain;name=a.txt;base64,eA==";
    case "schedule":
      return "0 9 * * *";
    default:
      return "value-1";
  }
}

/** Fills every blank shown field, objects included. */
function fill(form: ResolvedForm, values: FormValues): Record<string, unknown> {
  const next: Record<string, unknown> = { ...values };
  for (const field of form.fields) {
    if (field.kind === "object" && field.form) {
      next[field.name] = fill(
        field.form,
        isRecord(next[field.name]) ? (next[field.name] as FormValues) : {},
      );
    } else if (
      !field.readOnly &&
      field.kind !== "hidden" &&
      // An optional patterned field (LLMWhisperer's page range) stays blank;
      // validate.test.ts checks real values against it.
      !(field.pattern && !field.required) &&
      (next[field.name] === undefined || next[field.name] === "")
    ) {
      next[field.name] = sample(field);
    }
  }
  return next;
}

type Scenario = Readonly<{ name: string; start: Record<string, unknown> }>;

/** Defaults, then every variant, then every option of every choice and every boolean flipped: the states a user can reach in one step. */
function scenarios(schema: JsonSchema): Scenario[] {
  const base = withDefaults(schema, {});
  const form = resolveSchema(schema, base);
  const out: Scenario[] = [{ name: "defaults", start: base }];
  for (const group of form.variants) {
    group.options.forEach((option, index) => {
      out.push({
        name: `variant ${option}`,
        start: withDefaults(schema, { ...base, [group.key]: index }),
      });
    });
  }
  for (const field of form.fields) {
    if (field.kind === "choice") {
      for (const option of field.options) {
        out.push({
          name: `${field.name} = ${option.value}`,
          start: withDefaults(schema, { ...base, [field.name]: option.raw }),
        });
      }
    }
    if (field.kind === "boolean") {
      out.push({
        name: `${field.name} = ${!base[field.name]}`,
        start: withDefaults(schema, {
          ...base,
          [field.name]: !base[field.name],
        }),
      });
    }
  }
  return out;
}

/** Each field as `name: kind`, `*` when required, an object's fields under it. */
function outline(form: ResolvedForm, prefix = ""): string[] {
  return form.fields.flatMap((f) => [
    `${prefix}${f.name}: ${f.kind}${f.required ? " *" : ""}`,
    ...(f.form ? outline(f.form, `${prefix}${f.name}.`) : []),
  ]);
}

/** Every property name at the top of the schema, in any branch, the form cannot show. */
function unshowable(schema: JsonSchema): string[] {
  const out: string[] = [];
  const visit = (node: JsonSchema | undefined) => {
    if (!node) {
      return;
    }
    for (const [name, property] of Object.entries(node.properties ?? {})) {
      const constraintOnly =
        property.type === undefined && property.title === undefined;
      if (!constraintOnly && !kindOf(property)) {
        out.push(name);
      }
    }
    for (const part of [
      ...(node.allOf ?? []),
      ...(node.oneOf ?? []),
      ...(node.anyOf ?? []),
      node.then,
      node.else,
      ...Object.values(node.dependencies ?? {}).filter(
        (d): d is JsonSchema => !Array.isArray(d),
      ),
    ]) {
      visit(part);
    }
  };
  visit(schema);
  return out;
}

const collapse = (text: string | null) =>
  (text ?? "").replace(/\s+/g, " ").trim();

/** The text of every label and legend on screen; the required asterisk sits in its own span. */
// The visible label: the screen-reader-only "(required)" left out.
const shownLabels = () =>
  new Set(
    Array.from(document.querySelectorAll("label, legend"), (e) => {
      const copy = e.cloneNode(true) as Element;
      for (const hidden of copy.querySelectorAll(".ui\\:sr-only")) {
        hidden.remove();
      }
      return collapse(copy.textContent);
    }),
  );

const label = (field: FieldSpec) =>
  collapse(field.required ? `${field.label} *` : field.label);

describe("schema fixtures", () => {
  it("cover the four endpoints", () => {
    const count = (endpoint: string) =>
      ALL.filter((f) => f.endpoint === endpoint).length;
    expect(count("adapter")).toBeGreaterThanOrEqual(30);
    expect(count("connector")).toBeGreaterThanOrEqual(14);
    expect(count("tool-settings")).toBeGreaterThanOrEqual(3);
    expect(count("workflow-endpoint")).toBe(4);
  });

  it("orders the file source settings as v0's object template did", () => {
    const fileSource = ALL.find(
      (f) => f.endpoint === "workflow-endpoint" && f.id === "src/file",
    );
    const schema = fileSource?.schema ?? {};
    const values = withDefaults(schema, {
      fileReprocessingHandling: "reprocess_after_interval",
    });
    expect(resolveSchema(schema, values).fields.map((f) => f.name)).toEqual([
      "folders",
      "processSubDirectories",
      "fileExtensions",
      "maxFiles",
      "fileProcessingOrder",
      "fileReprocessingHandling",
      "reprocessInterval",
      "intervalUnit",
    ]);
  });

  it("shows the expected fields in every reachable branch, blank and filled", async () => {
    const list = (lines: readonly string[]) =>
      lines.length > 0
        ? lines.map((line) => `- ${line}`).join("\n")
        : "- (none)";
    const doc = ALL.flatMap(({ endpoint, id, schema }) => [
      `## ${endpoint} ${id}`,
      ...scenarios(schema).flatMap(({ name, start }) => {
        const blank = outline(resolveSchema(schema, start));
        const filled = outline(
          resolveSchema(schema, fill(resolveSchema(schema, start), start)),
        );
        const same = blank.join("\n") === filled.join("\n");
        return [
          `### ${name}`,
          list(blank),
          ...(same ? [] : ["Once filled:", list(filled)]),
        ];
      }),
    ]);
    await expect(
      `# Fields each schema fixture shows\n\n${doc.join("\n\n")}\n`,
    ).toMatchFileSnapshot("./__snapshots__/fields.md");
  });

  describe.each(
    ALL.map((f) => [`${f.endpoint} ${f.id}`, f] as const),
  )("%s", (_, { schema }) => {
    it("has a widget for every property", () => {
      expect(unshowable(schema)).toEqual([]);
    });

    it("renders every shown field", () => {
      const values = withDefaults(schema, {});
      renderV1(
        <SchemaForm
          schema={schema}
          values={values}
          onChange={() => undefined}
        />,
      );
      const shown = (form: ResolvedForm): FieldSpec[] =>
        form.fields.flatMap((f) =>
          f.form ? [f, ...shown(f.form)] : f.kind === "hidden" ? [] : [f],
        );
      const labels = shownLabels();
      for (const field of shown(resolveSchema(schema, values))) {
        expect(labels.has(label(field)), field.name).toBe(true);
      }
    });

    it("validates and submits every reachable branch once filled", () => {
      for (const { start } of scenarios(schema)) {
        const values = fill(resolveSchema(schema, start), start);
        const form = resolveSchema(schema, values);
        expect(validate(form, values), JSON.stringify(start)).toEqual({});
        const payload = submitValues(schema, values);
        expect(
          Object.keys(payload).some((k) => k.startsWith(VARIANT_PREFIX)),
        ).toBe(false);
        for (const field of form.fields) {
          if (field.required && !field.readOnly && field.kind !== "hidden") {
            expect(payload, field.name).toHaveProperty(field.name);
          }
        }
        expect(JSON.parse(JSON.stringify(payload))).toEqual(payload);
      }
    });

    it("reports each blank required field", () => {
      const form = resolveSchema(schema, {});
      const errors = validate(form, {});
      for (const field of form.fields) {
        if (
          field.required &&
          !field.readOnly &&
          field.kind !== "hidden" &&
          field.kind !== "object"
        ) {
          expect(errors[field.name], field.name).toBe(
            `${field.label} is required.`,
          );
        }
      }
    });
  });
});
