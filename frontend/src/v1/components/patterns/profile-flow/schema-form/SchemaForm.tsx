// SEAM: replace with P1-T20 SchemaForm (UN-4416). Keep the props: the flow
// passes a provider schema and owns the values, so the swap stays local.

import { Field, Input, SecretField } from "@v1/components/ui/form";
import { SegmentedControl, Select } from "@v1/components/ui/select";
import { Switch } from "@v1/components/ui/toggles";
import { cn } from "@v1/lib/cn";
import { type JSX, useId, useMemo } from "react";
import {
  type FieldSpec,
  type FormValues,
  type JsonSchema,
  resolveSchema,
  type VariantGroup,
} from "./resolve";

export type SchemaFormProps = Readonly<{
  schema: JsonSchema;
  values: FormValues;
  onChange: (values: Record<string, unknown>) => void;
  /** One message per field name. */
  errors?: Readonly<Record<string, string>>;
  disabled?: boolean;
  className?: string;
}>;

function FieldControl({
  field,
  value,
  onValue,
  disabled,
  invalid,
}: Readonly<{
  field: FieldSpec;
  value: unknown;
  onValue: (value: unknown) => void;
  disabled?: boolean;
  invalid: boolean;
}>): JSX.Element {
  switch (field.kind) {
    case "boolean":
      return (
        <Switch
          label={field.label}
          description={field.description}
          checked={value === true}
          onCheckedChange={(checked) => onValue(checked)}
          disabled={disabled}
          name={field.name}
        />
      );
    case "choice":
      return (
        <Select
          name={field.name}
          options={field.options}
          value={
            value === undefined || value === null ? undefined : String(value)
          }
          onValueChange={onValue}
          placeholder="Select…"
          disabled={disabled}
          invalid={invalid}
        />
      );
    case "secret":
      return (
        <SecretField
          name={field.name}
          value={typeof value === "string" ? value : ""}
          onChange={(event) => onValue(event.target.value)}
          placeholder={field.placeholder}
          disabled={disabled}
        />
      );
    case "number":
      return (
        <Input
          name={field.name}
          type="number"
          inputMode={field.integer ? "numeric" : "decimal"}
          step={field.integer ? 1 : "any"}
          min={field.minimum}
          max={field.maximum}
          value={value === undefined || value === null ? "" : String(value)}
          onChange={(event) =>
            onValue(event.target.value === "" ? "" : Number(event.target.value))
          }
          placeholder={field.placeholder}
          disabled={disabled}
        />
      );
    default:
      return (
        <Input
          name={field.name}
          value={typeof value === "string" ? value : ""}
          onChange={(event) => onValue(event.target.value)}
          placeholder={field.placeholder}
          disabled={disabled}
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

/** The provider's configuration form, built from its JSON schema. */
export function SchemaForm({
  schema,
  values,
  onChange,
  errors = {},
  disabled,
  className,
}: SchemaFormProps): JSX.Element {
  const resolved = useMemo(
    () => resolveSchema(schema, values),
    [schema, values],
  );
  const setValue = (name: string, value: unknown) =>
    onChange({ ...values, [name]: value });

  // A variant's chooser sits right before the variant's first field.
  const chooserBefore = new Map<string, VariantGroup>();
  const trailing: VariantGroup[] = [];
  for (const group of resolved.variants) {
    const first = group.fieldNames[0];
    if (first) {
      chooserBefore.set(first, group);
    } else {
      trailing.push(group);
    }
  }

  const chooser = (group: VariantGroup) => (
    <VariantChooser
      key={group.key}
      group={group}
      disabled={disabled}
      onSelect={(index) => setValue(group.key, index)}
    />
  );

  return (
    <div className={cn("ui:grid ui:gap-4", className)} data-slot="schema-form">
      {resolved.fields.map((field) => {
        const group = chooserBefore.get(field.name);
        const error = errors[field.name];
        return (
          <div key={field.name} className="ui:contents">
            {group && chooser(group)}
            {field.kind === "boolean" ? (
              <div className="ui:grid ui:gap-1.5">
                <FieldControl
                  field={field}
                  value={values[field.name]}
                  onValue={(value) => setValue(field.name, value)}
                  disabled={disabled}
                  invalid={Boolean(error)}
                />
              </div>
            ) : (
              <Field
                label={field.required ? `${field.label} *` : field.label}
                helperText={field.description}
                error={error}
                disabled={disabled}
              >
                <FieldControl
                  field={field}
                  value={values[field.name]}
                  onValue={(value) => setValue(field.name, value)}
                  disabled={disabled}
                  invalid={Boolean(error)}
                />
              </Field>
            )}
          </div>
        );
      })}
      {trailing.map(chooser)}
    </div>
  );
}
