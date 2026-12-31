import { DatePicker } from "@v1/components/ui/date";
import {
  ErrorText,
  Field,
  Input,
  joinIds,
  SecretField,
} from "@v1/components/ui/form";
import {
  MultiSelect,
  SegmentedControl,
  Select,
} from "@v1/components/ui/select";
import { Switch } from "@v1/components/ui/toggles";
import { cn } from "@v1/lib/cn";
import { type JSX, type ReactNode, useId, useMemo, useRef } from "react";
import {
  CheckboxGroup,
  DateTimeInput,
  Description,
  OAuthButton,
  type OAuthButtonProps,
  ScheduleInput,
  TagsInput,
} from "./controls";
import { FileInput } from "./FileInput";
import { isRecord, resolveSchema } from "./resolve";
import type {
  FieldSpec,
  FormValues,
  JsonSchema,
  ResolvedForm,
  VariantGroup,
} from "./types";

export type SchemaFormProps = Readonly<{
  schema: JsonSchema;
  /** The values the form shows; the caller owns them (see `withDefaults`). */
  values: FormValues;
  /** Every change, with the whole next values object. */
  onChange: (values: Record<string, unknown>) => void;
  /** One message per field, keyed by its dotted path (`safety_settings.hate_speech`): `validate`'s output, or the server's. */
  errors?: Readonly<Partial<Record<string, string>>>;
  disabled?: boolean;
  /** Shows the schema's own description above the fields. Off by default: the caller usually titles the form. */
  showDescription?: boolean;
  /** A connector's sign-in button, shown first. */
  oauth?: OAuthButtonProps;
  className?: string;
}>;

const NO_ERRORS: Readonly<Partial<Record<string, string>>> = {};

type Change = (value: unknown) => void;

type ControlProps = Readonly<{
  field: FieldSpec;
  value: unknown;
  onValue: Change;
  disabled?: boolean;
  invalid: boolean;
  describedBy?: string;
}>;

const asText = (value: unknown): string =>
  typeof value === "string" ||
  (typeof value === "number" && !Number.isNaN(value))
    ? String(value)
    : "";

const asList = (value: unknown): unknown[] =>
  Array.isArray(value) ? value : [];

// Controls that cannot carry aria-required: their label says "required" to assistive tech instead.
const NAMES_REQUIRED: ReadonlySet<FieldSpec["kind"]> = new Set([
  "choice",
  "multi-choice",
  "checkboxes",
  "file",
  "boolean",
  "date",
]);

const INPUT_TYPES: Partial<Record<FieldSpec["kind"], string>> = {
  email: "email",
  url: "url",
  time: "time",
  color: "color",
};

/** The control for one field, inside its Field (which names and describes it). */
function Control({
  field,
  value,
  onValue,
  disabled,
  invalid,
  describedBy,
}: ControlProps): JSX.Element {
  const common = {
    name: field.name,
    disabled,
    readOnly: field.readOnly || undefined,
    invalid,
    "aria-describedby": describedBy,
    "aria-required": field.required || undefined,
  };
  switch (field.kind) {
    case "choice": {
      const selected = field.options.find((o) => o.raw === value);
      return (
        <Select
          name={field.name}
          options={field.options}
          value={selected?.value ?? ""}
          onValueChange={(next) =>
            onValue(field.options.find((o) => o.value === next)?.raw)
          }
          placeholder="Select…"
          disabled={disabled || field.readOnly}
          invalid={invalid}
          aria-describedby={describedBy}
        />
      );
    }
    case "multi-choice": {
      const raw = asList(value);
      return (
        <MultiSelect
          name={field.name}
          options={field.options}
          value={field.options
            .filter((o) => raw.includes(o.raw))
            .map((o) => o.value)}
          onValueChange={(next) =>
            onValue(
              field.options
                .filter((o) => next.includes(o.value))
                .map((o) => o.raw),
            )
          }
          placeholder="Select…"
          disabled={disabled || field.readOnly}
          invalid={invalid}
          aria-describedby={describedBy}
        />
      );
    }
    case "checkboxes":
      return (
        <CheckboxGroup
          {...common}
          options={field.options}
          value={asList(value)}
          onValue={onValue}
        />
      );
    case "tags":
      return (
        <TagsInput
          {...common}
          value={asList(value).map(String)}
          onValue={onValue}
          placeholder={field.placeholder}
          unique={field.uniqueItems}
        />
      );
    case "secret":
      return (
        <SecretField
          {...common}
          value={asText(value)}
          onChange={(event) => onValue(event.target.value)}
          placeholder={field.placeholder}
        />
      );
    case "number":
      return (
        <Input
          {...common}
          type="number"
          inputMode={field.integer ? "numeric" : "decimal"}
          step={field.integer ? 1 : (field.multipleOf ?? "any")}
          min={field.minimum}
          max={field.maximum}
          // The number itself, not its text: React then keeps "1.0" as typed.
          value={
            typeof value === "number" && !Number.isNaN(value)
              ? value
              : asText(value)
          }
          onChange={(event) => {
            const { value: text, validity } = event.target;
            // Text the browser cannot read as a number reports "": kept as NaN, which validate rejects.
            if (validity.badInput) {
              onValue(Number.NaN);
            } else {
              onValue(text === "" ? "" : Number(text));
            }
          }}
          placeholder={field.placeholder}
        />
      );
    case "date":
      return (
        <DatePicker
          name={field.name}
          value={asText(value)}
          onValueChange={onValue}
          clearable={!field.required}
          placeholder={field.placeholder}
          disabled={disabled}
          readOnly={field.readOnly}
          invalid={invalid}
          aria-describedby={describedBy}
        />
      );
    case "date-time":
      return <DateTimeInput {...common} value={value} onValue={onValue} />;
    case "schedule":
      return (
        <ScheduleInput
          {...common}
          value={asText(value)}
          onValue={onValue}
          placeholder={field.placeholder}
        />
      );
    case "file":
      return (
        <FileInput
          value={typeof value === "string" && value !== "" ? value : undefined}
          onValue={onValue}
          disabled={disabled || field.readOnly}
          invalid={invalid}
          aria-describedby={describedBy}
        />
      );
    default:
      return (
        <Input
          {...common}
          type={INPUT_TYPES[field.kind] ?? "text"}
          value={asText(value)}
          onChange={(event) => onValue(event.target.value)}
          placeholder={field.placeholder}
        />
      );
  }
}

function VariantChooser({
  group,
  onSelect,
  disabled,
}: Readonly<{
  group: VariantGroup;
  onSelect: (index: number) => void;
  disabled?: boolean;
}>): JSX.Element {
  const labelId = useId();
  const options = group.options.map((label, index) => ({
    value: String(index),
    label,
  }));
  const value = String(group.selected);
  const onValueChange = (next: string) => onSelect(Number(next));
  return (
    <div className="ui:grid ui:gap-1.5">
      <span id={labelId} className="ui:text-body-small ui:font-medium">
        Connect with
      </span>
      {options.length >= 2 && options.length <= 5 ? (
        <SegmentedControl
          aria-labelledby={labelId}
          options={options}
          value={value}
          onValueChange={onValueChange}
          disabled={disabled}
        />
      ) : (
        <Select
          aria-labelledby={labelId}
          options={options}
          value={value}
          onValueChange={onValueChange}
          disabled={disabled}
        />
      )}
    </div>
  );
}

type LevelProps = Readonly<{
  form: ResolvedForm;
  values: FormValues;
  onChange: (values: Record<string, unknown>) => void;
  errors: Readonly<Partial<Record<string, string>>>;
  /** The dotted path of this level, "" at the root. */
  prefix: string;
  disabled?: boolean;
}>;

/** One field: its control, label, Markdown description and error. */
function SchemaField({
  field,
  path,
  value,
  onValue,
  errors,
  disabled,
  onChildValues,
}: Readonly<{
  field: FieldSpec;
  path: string;
  value: unknown;
  onValue: Change;
  errors: Readonly<Partial<Record<string, string>>>;
  disabled?: boolean;
  onChildValues: (values: Record<string, unknown>) => void;
}>): JSX.Element | null {
  const descriptionId = useId();
  const errorId = useId();
  const error = errors[path];
  const description = field.description ? (
    <Description id={descriptionId}>{field.description}</Description>
  ) : null;
  const describedBy = field.description ? descriptionId : undefined;
  // The asterisk is for the eye; the control carries aria-required, or the label says it.
  const label = (
    <>
      {field.label}
      {field.required && <span aria-hidden> *</span>}
      {field.required && NAMES_REQUIRED.has(field.kind) && (
        <span className="ui:sr-only"> (required)</span>
      )}
    </>
  );

  if (field.kind === "hidden") {
    return <input type="hidden" name={field.name} value={asText(value)} />;
  }
  if (field.kind === "object" && field.form) {
    return (
      <fieldset
        className="ui:grid ui:gap-4 ui:rounded-lg ui:border ui:border-border ui:p-4"
        aria-describedby={joinIds(describedBy, error ? errorId : undefined)}
        disabled={disabled}
      >
        <legend className="ui:px-1 ui:text-body-small ui:font-medium">
          {label}
        </legend>
        {description}
        {error && <ErrorText id={errorId}>{error}</ErrorText>}
        <Level
          form={field.form}
          values={isRecord(value) ? (value as FormValues) : {}}
          onChange={onChildValues}
          errors={errors}
          prefix={path}
          disabled={disabled}
        />
      </fieldset>
    );
  }
  if (field.kind === "boolean") {
    return (
      <div className="ui:grid ui:gap-1.5">
        <Switch
          label={label}
          checked={value === true}
          onCheckedChange={(checked) => onValue(checked)}
          disabled={disabled || field.readOnly}
          name={field.name}
          aria-invalid={error ? true : undefined}
          aria-describedby={joinIds(describedBy, error ? errorId : undefined)}
        />
        {description}
        {error && <ErrorText id={errorId}>{error}</ErrorText>}
      </div>
    );
  }
  return (
    <Field
      label={label}
      error={error}
      disabled={disabled}
      readOnly={field.readOnly}
    >
      <Control
        field={field}
        value={value}
        onValue={onValue}
        disabled={disabled}
        invalid={Boolean(error)}
        describedBy={describedBy}
      />
      {description}
    </Field>
  );
}

/** The fields of one object level, each variant chooser before its variant's first field. */
function Level({
  form,
  values,
  onChange,
  errors,
  prefix,
  disabled,
}: LevelProps): JSX.Element {
  // The values at call time: a file read that ends later must not undo edits made meanwhile.
  const latest = useRef(values);
  latest.current = values;
  const setValue = (name: string, value: unknown) =>
    onChange({ ...latest.current, [name]: value });

  const chooserBefore = new Map<string, VariantGroup>();
  const trailing: VariantGroup[] = [];
  for (const group of form.variants) {
    const first = group.fieldNames[0];
    if (first) {
      chooserBefore.set(first, group);
    } else {
      trailing.push(group);
    }
  }
  const chooser = (group: VariantGroup): ReactNode => (
    <VariantChooser
      key={group.key}
      group={group}
      disabled={disabled}
      onSelect={(index) => setValue(group.key, index)}
    />
  );

  // One flat keyed list: a chooser keeps its node, and focus, when its variant's fields change.
  return (
    <>
      {form.fields.flatMap((field) => {
        const group = chooserBefore.get(field.name);
        const path = prefix ? `${prefix}.${field.name}` : field.name;
        const shown = (
          <SchemaField
            key={`field:${field.name}`}
            field={field}
            path={path}
            value={values[field.name]}
            onValue={(value) => setValue(field.name, value)}
            onChildValues={(child) => setValue(field.name, child)}
            errors={errors}
            disabled={disabled}
          />
        );
        return group ? [chooser(group), shown] : [shown];
      })}
      {trailing.map(chooser)}
    </>
  );
}

/**
 * A form built from a JSON schema with v1 controls. The caller owns the
 * values: seed them with `withDefaults`, check them with `validate` and send
 * `submitValues` (or `submittable`). See README.md for the widget map.
 */
export function SchemaForm({
  schema,
  values,
  onChange,
  errors = NO_ERRORS,
  disabled,
  showDescription = false,
  oauth,
  className,
}: SchemaFormProps): JSX.Element {
  const resolved = useMemo(
    () => resolveSchema(schema, values),
    [schema, values],
  );
  const descriptionId = useId();
  return (
    <div className={cn("ui:grid ui:gap-4", className)} data-slot="schema-form">
      {showDescription && resolved.description && (
        <Description id={descriptionId}>{resolved.description}</Description>
      )}
      {oauth && (
        <OAuthButton {...oauth} disabled={disabled || oauth.disabled} />
      )}
      <Level
        form={resolved}
        values={values}
        onChange={onChange}
        errors={errors}
        prefix=""
        disabled={disabled}
      />
    </div>
  );
}
