/*
 * Turns a JSON schema and the current values into the fields to show. It
 * reads what the adapter, connector, tool-settings and workflow endpoint
 * schemas use: `properties`, `required`, `allOf`, `if`/`then`/`else` on a
 * `const` or `enum`, `oneOf`/`anyOf` (a choice of variant), `dependencies`
 * (enum-keyed `oneOf` branches, plain subschemas and property lists), nested
 * objects, arrays and `ui:order`. A later declaration of a field (a branch)
 * merges into the earlier one, so a `then` can change a field's description.
 */

import type {
  FieldKind,
  FieldOption,
  FieldSpec,
  FormValues,
  JsonSchema,
  JsonValue,
  ResolvedForm,
  VariantGroup,
} from "./types";

/** Values keys that hold a variant choice; never sent to the server. */
export const VARIANT_PREFIX = "__variant:";

export const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const sameValue = (a: unknown, b: unknown): boolean =>
  a === b || (a == null && b == null);

/** Undefined, null, "" and [] count as not filled in. */
export const isBlank = (value: unknown): boolean =>
  value === undefined ||
  value === null ||
  value === "" ||
  (Array.isArray(value) && value.length === 0);

const typesOf = (schema: JsonSchema): readonly (string | undefined)[] =>
  Array.isArray(schema.type) ? schema.type : [schema.type as string];

/** Whether `values` meets a schema used as an `if` or a dependency branch. */
export function matches(schema: JsonSchema, values: FormValues): boolean {
  const props = schema.properties ?? {};
  for (const [name, rule] of Object.entries(props)) {
    const value = values[name];
    // `properties` constrains only the keys present, as JSON Schema reads it.
    if (value === undefined) {
      continue;
    }
    if ("const" in rule && !sameValue(value, rule.const)) {
      return false;
    }
    if (rule.enum && !rule.enum.some((option) => sameValue(option, value))) {
      return false;
    }
  }
  if (!(schema.required ?? []).every((name) => !isBlank(values[name]))) {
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

const STRING_FORMATS: Readonly<Record<string, FieldKind>> = {
  password: "secret",
  email: "email",
  uri: "url",
  url: "url",
  date: "date",
  "alt-date": "date",
  time: "time",
  "date-time": "date-time",
  "alt-datetime": "date-time",
  color: "color",
  "data-url": "file",
  cron: "schedule",
};

const UI_WIDGETS: Readonly<Record<string, FieldKind>> = {
  hidden: "hidden",
  password: "secret",
  updown: "number",
  "alt-date": "date",
  "alt-datetime": "date-time",
  schedule: "schedule",
  file: "file",
};

function arrayKind(schema: JsonSchema): FieldKind | null {
  const items = schema.items ?? {};
  if (items.enum) {
    return schema["ui:widget"] === "checkboxes" ? "checkboxes" : "multi-choice";
  }
  return typesOf(items).includes("string") || items.type === undefined
    ? "tags"
    : null;
}

/** The widget for a property, or null when the form cannot show it. */
export function kindOf(schema: JsonSchema): FieldKind | null {
  const types = typesOf(schema);
  const widget = schema["ui:widget"];
  if (types.includes("array")) {
    return arrayKind(schema);
  }
  if (widget && UI_WIDGETS[widget]) {
    return UI_WIDGETS[widget];
  }
  if (schema.enum) {
    return "choice";
  }
  if (types.includes("object")) {
    return schema.properties ? "object" : null;
  }
  if (types.includes("boolean")) {
    return "boolean";
  }
  if (types.includes("number") || types.includes("integer")) {
    return "number";
  }
  if (types.includes("string") || schema.type === undefined) {
    return STRING_FORMATS[schema.format ?? ""] ?? "text";
  }
  return null;
}

/** An enum value as text; an object or list one as its JSON. */
const asOptionText = (raw: JsonValue): string =>
  typeof raw === "object" && raw !== null ? JSON.stringify(raw) : String(raw);

/** Marks an option value that is not its own text: a blank or repeated one. */
const OPTION_INDEX_PREFIX = "__option:";

function optionsOf(schema: JsonSchema): FieldOption[] {
  const source = schema.enum ?? schema.items?.enum ?? [];
  const names = schema.enumNames ?? schema.items?.enumNames;
  const seen = new Set<string>();
  return source.map((raw, index) => {
    const text = asOptionText(raw);
    // A select item's value must be non-empty and unique; the raw value is what is kept.
    const value =
      text === "" || seen.has(text) ? `${OPTION_INDEX_PREFIX}${index}` : text;
    seen.add(value);
    return {
      value,
      label: names?.[index] ?? (text === "" ? "None" : text),
      raw,
    };
  });
}

/** A required field's blank default is no default: the field starts empty. */
function usableDefault(
  schema: JsonSchema,
  required: boolean,
): JsonValue | undefined {
  const value = schema.default;
  if (value === null || (required && value === "")) {
    return undefined;
  }
  return value;
}

function toField(
  name: string,
  schema: JsonSchema,
  required: boolean,
  values: FormValues,
): FieldSpec | null {
  const kind = kindOf(schema);
  if (!kind) {
    return null;
  }
  const example = schema.examples?.[0];
  const nested = isRecord(values[name]) ? values[name] : {};
  return {
    name,
    kind,
    label: schema.title ?? name,
    description: schema.description,
    placeholder:
      schema.placeholder ?? (typeof example === "string" ? example : undefined),
    required,
    readOnly: schema.readOnly === true,
    integer: typesOf(schema).includes("integer") || schema.multipleOf === 1,
    minimum: schema.minimum,
    maximum: schema.maximum,
    exclusiveMinimum: schema.exclusiveMinimum,
    exclusiveMaximum: schema.exclusiveMaximum,
    multipleOf: schema.multipleOf,
    minLength: schema.minLength,
    maxLength: schema.maxLength,
    pattern: schema.pattern,
    minItems: schema.minItems,
    maxItems: schema.maxItems,
    uniqueItems: schema.uniqueItems === true,
    default: usableDefault(schema, required),
    options: optionsOf(schema),
    form: kind === "object" ? resolveSchema(schema, nested) : undefined,
  };
}

type Acc = { fields: FieldSpec[]; variants: VariantGroup[] };

const defined = <T extends object>(value: T): Partial<T> =>
  Object.fromEntries(
    Object.entries(value).filter(([, v]) => v !== undefined),
  ) as Partial<T>;

function addField(acc: Acc, field: FieldSpec): void {
  const index = acc.fields.findIndex((f) => f.name === field.name);
  if (index === -1) {
    acc.fields.push(field);
    return;
  }
  const prior = acc.fields[index];
  // A later declaration wins key by key.
  acc.fields[index] = {
    ...prior,
    ...defined(field),
    label: field.label === field.name ? prior.label : field.label,
    required: prior.required || field.required,
    options: field.options.length > 0 ? field.options : prior.options,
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
      (option.required ?? []).every((name) => !isBlank(values[name])),
  );
  if (filled !== -1) {
    return filled;
  }
  // A variant with any of its own fields filled: a saved profile mid-edit.
  const touched = options.findIndex((option) =>
    Object.keys(option.properties ?? {}).some((name) => !isBlank(values[name])),
  );
  return Math.max(0, touched);
}

/** `known` with what a branch's untyped redeclaration adds: its description, choices, default and limits. */
function narrowed(
  known: FieldSpec,
  prop: JsonSchema,
  required: boolean,
): FieldSpec {
  const choices = prop.enum ? optionsOf(prop) : undefined;
  return {
    ...known,
    ...defined({
      description: prop.description,
      default:
        prop.default === undefined
          ? undefined
          : usableDefault(prop, required || known.required),
      minimum: prop.minimum,
      maximum: prop.maximum,
      exclusiveMinimum: prop.exclusiveMinimum,
      exclusiveMaximum: prop.exclusiveMaximum,
      multipleOf: prop.multipleOf,
      minLength: prop.minLength,
      maxLength: prop.maxLength,
      pattern: prop.pattern,
      minItems: prop.minItems,
      maxItems: prop.maxItems,
    }),
    kind: choices && known.kind !== "choice" ? "choice" : known.kind,
    options: choices ?? known.options,
  };
}

function walkProperties(
  schema: JsonSchema,
  values: FormValues,
  acc: Acc,
): void {
  const required = schema.required ?? [];
  for (const [name, prop] of Object.entries(schema.properties ?? {})) {
    const known = acc.fields.find((f) => f.name === name);
    // An untyped, untitled redeclaration (a branch's `enum`, `default` or
    // `description`) narrows the field rather than replacing it.
    if (known && prop.title === undefined && prop.type === undefined) {
      const index = acc.fields.indexOf(known);
      acc.fields[index] = narrowed(known, prop, required.includes(name));
      continue;
    }
    const field = toField(name, prop, required.includes(name), values);
    if (field) {
      addField(acc, field);
    }
  }
  markRequired(acc, required);
}

function walkVariants(
  choice: readonly JsonSchema[],
  values: FormValues,
  acc: Acc,
  path: string,
): void {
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

function walkDependency(
  name: string,
  dependency: JsonSchema | readonly string[],
  values: FormValues,
  acc: Acc,
  path: string,
): void {
  if (Array.isArray(dependency)) {
    // A property dependency: once `name` is filled, these are required.
    if (!isBlank(values[name])) {
      markRequired(acc, dependency as readonly string[]);
    }
    return;
  }
  const sub = dependency as JsonSchema;
  if (!sub.oneOf) {
    if (!isBlank(values[name])) {
      walk(sub, values, acc, `${path}.dep.${name}`);
    }
    return;
  }
  const value =
    values[name] ?? acc.fields.find((f) => f.name === name)?.default;
  // A dependency applies only once its key has a value.
  if (value === undefined) {
    return;
  }
  const branch = sub.oneOf.find((b) =>
    matches(
      { properties: { [name]: b.properties?.[name] ?? {} } },
      { [name]: value },
    ),
  );
  if (branch) {
    // The branch's own `name` entry picks the branch; it does not narrow the field.
    const { [name]: _picker, ...rest } = branch.properties ?? {};
    walk({ ...branch, properties: rest }, values, acc, `${path}.dep.${name}`);
  }
}

function walk(
  schema: JsonSchema,
  values: FormValues,
  acc: Acc,
  path: string,
): void {
  walkProperties(schema, values, acc);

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
    walkVariants(choice, values, acc, path);
  }

  for (const [name, dependency] of Object.entries(schema.dependencies ?? {})) {
    walkDependency(name, dependency, values, acc, path);
  }
}

/** Orders fields by `ui:order`; `*` stands for every field not listed, in schema order. */
function ordered(
  fields: readonly FieldSpec[],
  order: readonly string[] | undefined,
): FieldSpec[] {
  if (!order) {
    return [...fields];
  }
  const listed = order.filter((name) => name !== "*");
  const rest = fields.filter((f) => !listed.includes(f.name));
  const byName = (name: string) => fields.filter((f) => f.name === name);
  const wildcard = order.indexOf("*");
  const head = (wildcard === -1 ? listed : order.slice(0, wildcard)).flatMap(
    byName,
  );
  const tail = wildcard === -1 ? [] : order.slice(wildcard + 1).flatMap(byName);
  return [...head, ...rest, ...tail];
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
    fields: ordered(acc.fields, schema?.["ui:order"]),
    variants: acc.variants,
  };
}

/** An object field's own values: what it holds, else its default, else none. */
function objectValues(field: FieldSpec, value: unknown): FormValues {
  if (isRecord(value)) {
    return value as FormValues;
  }
  return isRecord(field.default) ? (field.default as FormValues) : {};
}

/**
 * Fills each shown field that has no value with its default, objects
 * included. Returns `values` itself when nothing was filled.
 */
function fillDefaults(form: ResolvedForm, values: FormValues): FormValues {
  let next: Record<string, unknown> | null = null;
  const set = (key: string, value: unknown) => {
    next ??= { ...values };
    next[key] = value;
  };
  // Pin each inferred variant, so clearing one of its fields does not switch it.
  for (const group of form.variants) {
    if (values[group.key] === undefined) {
      set(group.key, group.selected);
    }
  }
  for (const field of form.fields) {
    const value = values[field.name];
    if (field.kind === "object" && field.form) {
      const own = objectValues(field, value);
      const filled = fillDefaults(field.form, own);
      if (filled !== value) {
        set(field.name, filled);
      }
    } else if (value === undefined && field.default !== undefined) {
      set(field.name, field.default);
    }
  }
  return next ?? values;
}

/** Each shown field's default, under the values already given. */
export function withDefaults(
  schema: JsonSchema,
  values: FormValues,
): Record<string, unknown> {
  let next: Record<string, unknown> = { ...values };
  // Defaults can reveal branches with defaults of their own; a few passes settle it.
  for (let pass = 0; pass < 4; pass += 1) {
    const filled = fillDefaults(resolveSchema(schema, next), next);
    if (filled === next) {
      break;
    }
    next = { ...filled };
  }
  // Settings the form cannot show still get their defaults: the server expects them.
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

/** Calls `visit` with every property the schema declares at its top level, in any branch. */
function eachProperty(
  schema: JsonSchema,
  visit: (name: string, property: JsonSchema) => void,
): void {
  const visitNode = (node: JsonSchema | undefined): void => {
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
      visitNode(part);
    }
    visitNode(node.if);
    visitNode(node.then);
    visitNode(node.else);
    for (const dependency of Object.values(node.dependencies ?? {})) {
      if (!Array.isArray(dependency)) {
        visitNode(dependency as JsonSchema);
      }
    }
  };
  visitNode(schema);
}

/**
 * The keys the form shows as fields, in any branch. Other keys in the values
 * (OAuth tokens, tool instance ids, settings the form cannot show) are not
 * the form's to change, so they pass through as they are.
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

/** An unshowable object property's default: its own, or its properties' defaults. */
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

/** A number field's typed value: a numeric string becomes a number, anything else stays. */
export function toNumber(value: unknown): unknown {
  if (typeof value === "string" && value.trim() !== "") {
    const n = Number(value);
    return Number.isNaN(n) ? value : n;
  }
  return value;
}

/** The values to send: shown fields only (objects too), blanks dropped, numbers typed, no variant keys. */
export function submittable(
  form: ResolvedForm,
  values: FormValues,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const field of form.fields) {
    const value = values[field.name];
    if (value === undefined || value === "" || value === null) {
      continue;
    }
    if (field.kind === "object" && field.form) {
      out[field.name] = submittable(
        field.form,
        isRecord(value) ? (value as FormValues) : {},
      );
    } else {
      out[field.name] = field.kind === "number" ? toNumber(value) : value;
    }
  }
  return out;
}

/**
 * The full payload: the shown fields' values plus every stored key the form
 * does not show (OAuth tokens, tool instance ids), which saving must not
 * lose. Fields of hidden branches and variant keys are dropped.
 */
export function submitValues(
  schema: JsonSchema,
  values: FormValues,
): Record<string, unknown> {
  return withUnshown(
    schema,
    values,
    submittable(resolveSchema(schema, values), values),
  );
}

/** `shown` plus the stored keys `schema` never shows, at every object level. */
function withUnshown(
  schema: JsonSchema,
  values: FormValues,
  shown: Record<string, unknown>,
): Record<string, unknown> {
  const fields = fieldKeys(schema);
  const out: Record<string, unknown> = Object.fromEntries(
    Object.entries(values).filter(
      ([key]) => !fields.has(key) && !key.startsWith(VARIANT_PREFIX),
    ),
  );
  Object.assign(out, shown);
  // Every declaration of an object field, from any branch: a key one of them shows is the form's.
  const objects = new Map<string, JsonSchema[]>();
  eachProperty(schema, (name, property) => {
    if (kindOf(property) === "object") {
      objects.set(name, [...(objects.get(name) ?? []), property]);
    }
  });
  for (const [name, declarations] of objects) {
    const nested = out[name];
    const stored = values[name];
    if (isRecord(nested) && isRecord(stored)) {
      out[name] = withUnshown(
        { allOf: declarations },
        stored as FormValues,
        nested,
      );
    }
  }
  return out;
}
