/*
 * Validation for the fields a schema shows, as a zod schema: the form
 * system's validator (P1-T06). `toZod` gives it to a caller as a zod schema;
 * `validate` runs it on the values and returns one message per invalid
 * field, keyed by its dotted path, for `errors`.
 */

import cronstrue from "cronstrue";
import { z } from "zod";
import { isBlank, isRecord, toNumber } from "./resolve";
import type { FieldSpec, FormValues, ResolvedForm } from "./types";

const MAX_LISTED_OPTIONS = 4;

/** A readable list of a choice's options, cut short after a few. */
function optionList(field: FieldSpec): string {
  const labels = field.options.map((o) => o.label);
  if (labels.length <= MAX_LISTED_OPTIONS) {
    return labels.join(", ");
  }
  const rest = labels.length - MAX_LISTED_OPTIONS;
  return `${labels.slice(0, MAX_LISTED_OPTIONS).join(", ")} (and ${rest} ${rest === 1 ? "other" : "others"})`;
}

/** Whether `pattern` compiles in JavaScript; a pattern only Python reads (`(?i)`) is not checked. */
function compile(pattern: string | undefined): RegExp | null {
  if (!pattern) {
    return null;
  }
  try {
    return new RegExp(pattern, "u");
  } catch {
    return null;
  }
}

/** Whether `value` is a multiple of `step`, within floating-point error. */
function isMultiple(value: number, step: number): boolean {
  const ratio = value / step;
  return (
    Math.abs(ratio - Math.round(ratio)) < 1e-9 * Math.max(1, Math.abs(ratio))
  );
}

export function isCron(value: string): boolean {
  try {
    cronstrue.toString(value, { throwExceptionOnParseError: true });
    return true;
  } catch {
    return false;
  }
}

function numberSchema(field: FieldSpec): z.ZodType {
  const { label } = field;
  let schema = z.number({ error: `${label} must be a number.` });
  if (field.integer) {
    schema = schema.int({ error: `${label} must be a whole number.` });
  }
  if (field.minimum !== undefined) {
    schema = schema.min(field.minimum, {
      error: `${label} must be at least ${field.minimum}.`,
    });
  }
  if (field.maximum !== undefined) {
    schema = schema.max(field.maximum, {
      error: `${label} must be at most ${field.maximum}.`,
    });
  }
  if (field.exclusiveMinimum !== undefined) {
    schema = schema.gt(field.exclusiveMinimum, {
      error: `${label} must be greater than ${field.exclusiveMinimum}.`,
    });
  }
  if (field.exclusiveMaximum !== undefined) {
    schema = schema.lt(field.exclusiveMaximum, {
      error: `${label} must be less than ${field.exclusiveMaximum}.`,
    });
  }
  const step = field.multipleOf;
  // multipleOf 1 is the integer rule, already checked.
  if (step !== undefined && step > 0 && step !== 1) {
    return schema.refine((n) => isMultiple(n, step), {
      error: `${label} must be a multiple of ${step}.`,
    });
  }
  return schema;
}

function stringSchema(field: FieldSpec): z.ZodType {
  const { label } = field;
  let schema = z.string({ error: `${label} must be text.` });
  if (field.kind === "url") {
    // z.url trims what it checks, but the value is sent as typed.
    schema = schema.regex(/^\S+$/, { error: `${label} must be a valid URL.` });
  }
  if (field.minLength !== undefined) {
    schema = schema.min(field.minLength, {
      error: `${label} must be at least ${field.minLength} characters.`,
    });
  }
  if (field.maxLength !== undefined) {
    schema = schema.max(field.maxLength, {
      error: `${label} must be at most ${field.maxLength} characters.`,
    });
  }
  const pattern = compile(field.pattern);
  if (pattern) {
    schema = schema.regex(pattern, {
      error: `${label} must match the required format.`,
    });
  }
  if (field.kind === "schedule") {
    return schema.refine(isCron, {
      error: `${label} must be a valid cron schedule.`,
    });
  }
  if (field.kind === "email") {
    return schema.pipe(
      z.email({ error: `${label} must be a valid email address.` }),
    );
  }
  if (field.kind === "url") {
    // `url` is a web address with a host; `uri` takes any scheme.
    const web =
      field.format === "url"
        ? { protocol: /^(?:https?|ftp)$/, hostname: WEB_HOST }
        : {};
    return schema.pipe(
      z.url({ ...web, error: `${label} must be a valid URL.` }),
    );
  }
  return schema;
}

/** A DNS name, an IPv4 address, or a bracketed IPv6 address as `URL.hostname` gives it. */
const WEB_HOST = new RegExp(
  `${z.regexes.hostname.source}|^\\[${z.regexes.ipv6.source.slice(1, -1)}\\]$`,
);

function arraySchema(field: FieldSpec): z.ZodType {
  const { label } = field;
  let schema = z.array(z.unknown(), { error: `${label} must be a list.` });
  if (field.kind !== "tags") {
    schema = schema.refine(
      (items) => items.every((v) => field.options.some((o) => o.raw === v)),
      { error: `${label} must only hold: ${optionList(field)}.` },
    );
  }
  if (field.minItems !== undefined) {
    schema = schema.min(field.minItems, {
      error: `${label} needs at least ${field.minItems} ${field.minItems === 1 ? "item" : "items"}.`,
    });
  }
  if (field.maxItems !== undefined) {
    schema = schema.max(field.maxItems, {
      error: `${label} takes at most ${field.maxItems} ${field.maxItems === 1 ? "item" : "items"}.`,
    });
  }
  if (field.uniqueItems) {
    return schema.refine(
      (items) =>
        new Set(items.map((i) => JSON.stringify(i))).size === items.length,
      { error: `${label} must not repeat an item.` },
    );
  }
  return schema;
}

function valueSchema(field: FieldSpec): z.ZodType {
  switch (field.kind) {
    case "number":
      return z.preprocess(toNumber, numberSchema(field));
    case "boolean":
      return z.boolean({ error: `${field.label} must be on or off.` });
    case "choice":
      return z
        .unknown()
        .refine((value) => field.options.some((o) => o.raw === value), {
          error: `${field.label} must be one of: ${optionList(field)}.`,
        });
    case "multi-choice":
    case "checkboxes":
    case "tags":
      return arraySchema(field);
    case "object":
      return z.preprocess(
        (value) => (isRecord(value) ? value : {}),
        toZod(field.form ?? { fields: [], variants: [] }),
      );
    case "hidden":
      return z.unknown();
    default:
      return stringSchema(field);
  }
}

function fieldSchema(field: FieldSpec): z.ZodType {
  const present = valueSchema(field);
  // A read-only field is the server's to fill; the user cannot fix it.
  if (field.readOnly || field.kind === "hidden") {
    return z.unknown();
  }
  // The form always shows an object's fields (withDefaults creates it), so
  // they are checked even before it has a value.
  if (field.kind === "object") {
    return present;
  }
  // An empty list is a value; minItems limits it.
  const blankToUndefined = (value: unknown) =>
    isBlank(value) && !Array.isArray(value) ? undefined : value;
  if (!field.required) {
    return z.preprocess(blankToUndefined, present.optional());
  }
  // z.unknown, not an optional schema: zod skips an absent key whose schema
  // is optional, so the required check would never run.
  return z.preprocess(
    blankToUndefined,
    z.unknown().transform((value, ctx) => {
      if (value === undefined) {
        ctx.addIssue({
          code: "custom",
          message: `${field.label} is required.`,
        });
        return z.NEVER;
      }
      const result = present.safeParse(value);
      if (!result.success) {
        for (const issue of result.error.issues) {
          ctx.addIssue({
            code: "custom",
            message: issue.message,
            path: issue.path,
          });
        }
        return z.NEVER;
      }
      return result.data;
    }),
  );
}

/** The zod schema for the fields `form` shows; unknown keys pass. */
export function toZod(form: ResolvedForm): z.ZodType {
  return z.looseObject(
    Object.fromEntries(form.fields.map((f) => [f.name, fieldSchema(f)])),
  );
}

/** One message per invalid shown field, keyed by its dotted path. */
export function validate(
  form: ResolvedForm,
  values: FormValues,
): Record<string, string> {
  const result = toZod(form).safeParse(values);
  const errors: Record<string, string> = {};
  for (const issue of result.error?.issues ?? []) {
    const path = issue.path.map(String).join(".");
    errors[path] ??= issue.message;
  }
  return errors;
}
