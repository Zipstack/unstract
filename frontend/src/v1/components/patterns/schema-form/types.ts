export type JsonValue =
  | string
  | number
  | boolean
  | null
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };

/**
 * The subset of JSON Schema (draft 7, as the adapter, connector and tool
 * schemas write it) that the form reads, plus rjsf's `enumNames` and
 * `ui:order` and an inline `ui:widget`. Any other keyword is ignored.
 */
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
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  multipleOf?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  minItems?: number;
  maxItems?: number;
  uniqueItems?: boolean;
  items?: JsonSchema;
  readOnly?: boolean;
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
  "ui:order"?: readonly string[];
  "ui:widget"?: string;
}>;

export type FormValues = Readonly<Record<string, unknown>>;

/** The widget a field renders as; README.md maps each to v0's widget. */
export type FieldKind =
  | "text"
  | "secret"
  | "email"
  | "url"
  | "number"
  | "boolean"
  | "choice"
  | "multi-choice"
  | "checkboxes"
  | "tags"
  | "object"
  | "date"
  | "time"
  | "date-time"
  | "color"
  | "hidden"
  | "file"
  | "schedule";

export type FieldOption = Readonly<{
  value: string;
  label: string;
  /** The enum value itself; `value` is its string form for the select. */
  raw: JsonValue;
}>;

export type FieldSpec = Readonly<{
  /** The key at this level of the values. */
  name: string;
  kind: FieldKind;
  label: string;
  description?: string;
  /** The schema's `format`; `url` and `uri` check differently. */
  format?: string;
  placeholder?: string;
  required: boolean;
  readOnly: boolean;
  integer: boolean;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  multipleOf?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  minItems?: number;
  maxItems?: number;
  uniqueItems: boolean;
  default?: JsonValue;
  options: readonly FieldOption[];
  /** An object field's own fields, resolved under its value. */
  form?: ResolvedForm;
}>;

/** A `oneOf`/`anyOf` outside `dependencies`: the user picks one variant. */
export type VariantGroup = Readonly<{
  /** The key the chosen index is kept under, at this level of the values. */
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
