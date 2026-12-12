/*
 * SEAM: replace with P1-T20 SchemaForm (UN-4416).
 *
 * Turns a provider's JSON schema and the current values into the flat list of
 * fields to show. It covers what the adapter and connector schemas use today:
 * `properties`, `required`, `allOf`, `if`/`then`/`else` on a `const` or
 * `enum`, `oneOf`/`anyOf` (a choice of variant) and `dependencies` with
 * `oneOf` branches keyed on an enum. Anything else is ignored.
 */

export type JsonValue =
  | string
  | number
  | boolean
  | null
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };

/** The subset of JSON Schema the seam reads. */
export type JsonSchema = Readonly<{
  title?: string;
  description?: string;
  type?: string | readonly string[];
  format?: string;
  default?: JsonValue;
  enum?: readonly JsonValue[];
  enumNames?: readonly string[];
  const?: JsonValue;
  minimum?: number;
  maximum?: number;
  multipleOf?: number;
  placeholder?: string;
  examples?: readonly JsonValue[];
  properties?: Readonly<Record<string, JsonSchema>>;
  required?: readonly string[];
  allOf?: readonly JsonSchema[];
  oneOf?: readonly JsonSchema[];
  anyOf?: readonly JsonSchema[];
  if?: JsonSchema;
  then?: JsonSchema;
  else?: JsonSchema;
  dependencies?: Readonly<Record<string, JsonSchema | readonly string[]>>;
}>;

export type FormValues = Readonly<Record<string, unknown>>;

export type FieldKind = "text" | "secret" | "number" | "boolean" | "choice";

export type FieldSpec = Readonly<{
  name: string;
  kind: FieldKind;
  label: string;
  description?: string;
  placeholder?: string;
  required: boolean;
  integer: boolean;
  minimum?: number;
  maximum?: number;
  default?: JsonValue;
  options: readonly Readonly<{ value: string; label: string }>[];
}>;

/** A `oneOf`/`anyOf` outside `dependencies`: the user picks one variant. */
export type VariantGroup = Readonly<{
  /** The key the chosen index is kept under in the values. */
  key: string;
  options: readonly string[];
  selected: number;
  /** The variant's own fields appear right after the chooser. */
  fieldNames: readonly string[];
}>;

export type ResolvedForm = Readonly<{
  title?: string;
  description?: string;
  fields: readonly FieldSpec[];
  variants: readonly VariantGroup[];
}>;

/** Values keys that hold a variant choice; never sent to the server. */
export const VARIANT_PREFIX = "__variant:";

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const sameValue = (a: unknown, b: unknown): boolean =>
  a === b || (a == null && b == null);

/** Whether `values` meets a schema used as an `if` or a dependency branch. */
export function matches(schema: JsonSchema, values: FormValues): boolean {
  const props = schema.properties ?? {};
  for (const [name, rule] of Object.entries(props)) {
    const value = values[name];
    if ("const" in rule && !sameValue(value, rule.const)) {
      return false;
    }
    if (rule.enum && !rule.enum.some((option) => sameValue(option, value))) {
      return false;
    }
  }
  if (
    !(schema.required ?? []).every(
      (name) => values[name] !== undefined && values[name] !== "",
    )
  ) {
    return false;
  }
  if (schema.allOf && !schema.allOf.every((part) => matches(part, values))) {
    return false;
  }
  if (schema.anyOf && !schema.anyOf.some((part) => matches(part, values))) {
    return false;
  }
  return (
    !schema.oneOf ||
    schema.oneOf.filter((part) => matches(part, values)).length === 1
  );
}

function kindOf(schema: JsonSchema): FieldKind | null {
  const types = Array.isArray(schema.type) ? schema.type : [schema.type];
  if (schema.enum) {
    return "choice";
  }
  if (types.includes("boolean")) {
    return "boolean";
  }
  if (types.includes("number") || types.includes("integer")) {
    return "number";
  }
  if (types.includes("string") || schema.type === undefined) {
    return schema.format === "password" ? "secret" : "text";
  }
  return null;
}

function toField(
  name: string,
  schema: JsonSchema,
  required: boolean,
): FieldSpec | null {
  const kind = kindOf(schema);
  if (!kind) {
    return null;
  }
  const types = Array.isArray(schema.type) ? schema.type : [schema.type];
  const example = schema.examples?.[0];
  return {
    name,
    kind,
    label: schema.title ?? name,
    description: schema?.description,
    placeholder:
      schema.placeholder ?? (typeof example === "string" ? example : undefined),
    required,
    integer: types.includes("integer") || schema.multipleOf === 1,
    minimum: schema.minimum,
    maximum: schema.maximum,
    default: schema.default,
    options: (schema.enum ?? []).map((value, index) => ({
      value: String(value),
      label: schema.enumNames?.[index] ?? String(value),
    })),
  };
}

type Acc = {
  fields: FieldSpec[];
  variants: VariantGroup[];
};

// Merges a later declaration of a field into the earlier one: a branch may
// narrow an enum or mark a field required without redefining it.
function addField(acc: Acc, field: FieldSpec): void {
  const index = acc.fields.findIndex((f) => f.name === field.name);
  if (index === -1) {
    acc.fields.push(field);
    return;
  }
  const prior = acc.fields[index];
  acc.fields[index] = {
    ...prior,
    required: prior.required || field.required,
    label: prior.label === prior.name ? field.label : prior.label,
    description: prior.description ?? field.description,
  };
}

function markRequired(acc: Acc, names: readonly string[]): void {
  acc.fields = acc.fields.map((f) =>
    names.includes(f.name) ? { ...f, required: true } : f,
  );
}

/** Which variant applies: the stored choice, else the first whose required fields are filled, else the first. */
function pickVariant(
  key: string,
  options: readonly JsonSchema[],
  values: FormValues,
): number {
  const stored = values[key];
  if (typeof stored === "number" && stored >= 0 && stored < options.length) {
    return stored;
  }
  const filled = options.findIndex(
    (option) =>
      (option.required ?? []).length > 0 &&
      (option.required ?? []).every(
        (name) => values[name] !== undefined && values[name] !== "",
      ),
  );
  return Math.max(0, filled);
}

function walk(
  schema: JsonSchema,
  values: FormValues,
  acc: Acc,
  path: string,
): void {
  const required = schema.required ?? [];
  for (const [name, prop] of Object.entries(schema.properties ?? {})) {
    // A property that only constrains (a dependency branch's `enum`) is not a new field.
    if (
      acc.fields.some((f) => f.name === name) &&
      prop.title === undefined &&
      prop.type === undefined
    ) {
      continue;
    }
    const field = toField(name, prop, required.includes(name));
    if (field) {
      addField(acc, field);
    }
  }
  markRequired(acc, required);

  (schema.allOf ?? []).forEach((part, index) => {
    walk(part, values, acc, `${path}.allOf${index}`);
  });

  if (schema.if) {
    const branch = matches(schema.if, values) ? schema.then : schema.else;
    if (branch) {
      walk(branch, values, acc, `${path}.if`);
    }
  }

  const choice = schema.oneOf ?? schema.anyOf;
  if (choice && choice.length > 0) {
    const key = `${VARIANT_PREFIX}${path}`;
    const selected = pickVariant(key, choice, values);
    const before = acc.fields.length;
    walk(choice[selected], values, acc, `${path}.oneOf${selected}`);
    acc.variants.push({
      key,
      options: choice.map(
        (option, index) => option.title ?? `Option ${index + 1}`,
      ),
      selected,
      fieldNames: acc.fields.slice(before).map((f) => f.name),
    });
  }

  for (const [name, dependency] of Object.entries(schema.dependencies ?? {})) {
    if (Array.isArray(dependency)) {
      continue;
    }
    const branches = (dependency as JsonSchema).oneOf;
    if (!branches) {
      walk(dependency as JsonSchema, values, acc, `${path}.dep.${name}`);
      continue;
    }
    const value =
      values[name] ?? acc.fields.find((f) => f.name === name)?.default;
    const branch = branches.find((b) =>
      matches(
        { properties: { [name]: b.properties?.[name] ?? {} } },
        {
          [name]: value,
        },
      ),
    );
    if (branch) {
      walk(branch, values, acc, `${path}.dep.${name}`);
    }
  }
}

/** The fields and variant choosers to show for `values`. */
export function resolveSchema(
  schema: JsonSchema,
  values: FormValues,
): ResolvedForm {
  const acc: Acc = { fields: [], variants: [] };
  if (isRecord(schema)) {
    walk(schema, values, acc, "root");
  }
  return {
    title: schema?.title,
    description: schema?.description,
    fields: acc.fields,
    variants: acc.variants,
  };
}

/** Each shown field's default, under the values already given. */
export function withDefaults(
  schema: JsonSchema,
  values: FormValues,
): Record<string, unknown> {
  const next: Record<string, unknown> = { ...values };
  // Defaults can reveal branches with defaults of their own; a few passes settle it.
  for (let pass = 0; pass < 4; pass += 1) {
    let changed = false;
    for (const field of resolveSchema(schema, next).fields) {
      if (next[field.name] === undefined && field.default !== undefined) {
        next[field.name] = field.default;
        changed = true;
      }
    }
    if (!changed) {
      break;
    }
  }
  // An inferred variant stays chosen: clearing one of its fields must not switch it.
  for (const variant of resolveSchema(schema, next).variants) {
    if (next[variant.key] === undefined) {
      next[variant.key] = variant.selected;
    }
  }
  // Settings the form cannot show still get their defaults, as v0 sends them.
  eachProperty(schema, (name, property) => {
    if (!kindOf(property) && next[name] === undefined) {
      const fallback = objectDefault(property);
      if (fallback !== undefined) {
        next[name] = fallback;
      }
    }
  });
  return next;
}

/** One message per invalid shown field. */
export function validate(
  form: ResolvedForm,
  values: FormValues,
): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const field of form.fields) {
    const value = values[field.name];
    const empty = value === undefined || value === null || value === "";
    if (empty) {
      if (field.required) {
        errors[field.name] = `${field.label} is required.`;
      }
      continue;
    }
    if (field.kind === "number") {
      const n = typeof value === "number" ? value : Number(value);
      if (Number.isNaN(n)) {
        errors[field.name] = `${field.label} must be a number.`;
      } else if (field.integer && !Number.isInteger(n)) {
        errors[field.name] = `${field.label} must be a whole number.`;
      } else if (field.minimum !== undefined && n < field.minimum) {
        errors[field.name] =
          `${field.label} must be at least ${field.minimum}.`;
      } else if (field.maximum !== undefined && n > field.maximum) {
        errors[field.name] = `${field.label} must be at most ${field.maximum}.`;
      }
    }
  }
  return errors;
}

/** Calls `visit` with every property the schema declares, in any branch. */
function eachProperty(
  schema: JsonSchema,
  visit: (name: string, property: JsonSchema) => void,
): void {
  const walk = (node: JsonSchema | undefined): void => {
    if (!isRecord(node)) {
      return;
    }
    for (const [name, property] of Object.entries(node.properties ?? {})) {
      visit(name, property);
    }
    for (const part of [
      ...(node.allOf ?? []),
      ...(node.oneOf ?? []),
      ...(node.anyOf ?? []),
    ]) {
      walk(part);
    }
    walk(node.if);
    walk(node.then);
    walk(node.else);
    for (const dependency of Object.values(node.dependencies ?? {})) {
      if (!Array.isArray(dependency)) {
        walk(dependency as JsonSchema);
      }
    }
  };
  walk(schema);
}

/**
 * The keys the form shows as fields, in any branch. Other keys in the values
 * (OAuth tokens, object settings such as Vertex AI's `safety_settings`) are
 * not the form's to change, so they pass through as they are.
 */
export function fieldKeys(schema: JsonSchema): Set<string> {
  const keys = new Set<string>();
  eachProperty(schema, (name, property) => {
    if (kindOf(property)) {
      keys.add(name);
    }
  });
  return keys;
}

/** An object property's default: its own, or its properties' defaults. */
function objectDefault(property: JsonSchema): JsonValue | undefined {
  if (property.default !== undefined) {
    return property.default;
  }
  const entries = Object.entries(property.properties ?? {})
    .map(([name, child]) => [name, objectDefault(child)] as const)
    .filter(([, value]) => value !== undefined);
  return entries.length
    ? (Object.fromEntries(entries) as { [key: string]: JsonValue })
    : undefined;
}

/** The values to send: shown fields only, with no variant keys. */
export function submittable(
  form: ResolvedForm,
  values: FormValues,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const field of form.fields) {
    const value = values[field.name];
    if (value === undefined || value === "") {
      continue;
    }
    out[field.name] =
      field.kind === "number" && typeof value === "string"
        ? Number(value)
        : value;
  }
  return out;
}
