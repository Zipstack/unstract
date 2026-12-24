import { useQuery } from "@tanstack/react-query";
import {
  type FieldSpec,
  type ResolvedForm,
  resolveSchema,
} from "@v1/components/patterns/schema-form";
import { ProviderLogo } from "@v1/components/ui/BrandMark";
import { Button } from "@v1/components/ui/button";
import {
  InlineAlert,
  Skeleton,
  SkeletonText,
} from "@v1/components/ui/feedback";
import { Drawer, DrawerSection } from "@v1/components/ui/overlay";
import { ApiError } from "@v1/services/errors";
import { type JSX, type ReactNode, useMemo } from "react";
import type { ProfileApi } from "./api";
import { normaliseProviderName } from "./providers";
import { TestStatus } from "./TestStatus";
import type { Profile } from "./types";
import type { ProfilePermissions } from "./usePermissions";

export type ProfileDrawerProps = Readonly<{
  api: ProfileApi;
  /** The row that was opened; the drawer loads its settings when the user may edit it. */
  profile: Profile;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  permissions: ProfilePermissions;
  onEdit: (profile: Profile) => void;
  onDelete: (profile: Profile) => void;
  /** P2-T12's health and Used in sections go here. */
  children?: ReactNode;
}>;

const formatDate = (iso: string) => {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleDateString(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
};

function Row({
  label,
  value,
}: Readonly<{ label: string; value: ReactNode }>): JSX.Element {
  return (
    <div className="ui:flex ui:items-baseline ui:justify-between ui:gap-4 ui:border-b ui:border-border ui:py-1.5 ui:last:border-b-0">
      <dt className="ui:text-body-small ui:text-muted-foreground">{label}</dt>
      <dd className="ui:min-w-0 ui:truncate ui:text-right ui:text-body-small">
        {value}
      </dd>
    </div>
  );
}

function display(value: unknown): string {
  if (value === undefined || value === null || value === "") {
    return "—";
  }
  if (typeof value === "boolean") {
    return value ? "On" : "Off";
  }
  const text =
    typeof value === "object" ? JSON.stringify(value) : String(value);
  // A connection URL can carry a password: `postgresql://user:pass@host/db`.
  return text.replace(/(\/\/[^/\s:@]*):[^@\s/]*@/g, "$1:••••@");
}

type SettingRow = Readonly<{
  key: string;
  label: string;
  field: FieldSpec;
  value: unknown;
  /** The field or an object holding it reads as a credential. */
  sensitive: boolean;
}>;

/** The shown fields, an object's own under its label; hidden ones never. */
function settingRows(
  form: ResolvedForm,
  values: Readonly<Record<string, unknown>>,
  parent?: Readonly<{ key: string; label: string; sensitive: boolean }>,
): SettingRow[] {
  return form.fields.flatMap((field): SettingRow[] => {
    if (field.kind === "hidden") {
      return [];
    }
    const key = parent ? `${parent.key}.${field.name}` : field.name;
    const label = parent ? `${parent.label} · ${field.label}` : field.label;
    const value = values[field.name];
    const sensitive = (parent?.sensitive ?? false) || isSensitive(field);
    if (field.kind === "object" && field.form) {
      const nested =
        typeof value === "object" && value !== null
          ? (value as Record<string, unknown>)
          : {};
      return settingRows(field.form, nested, { key, label, sensitive });
    }
    return [{ key, label, field, value, sensitive }];
  });
}

/** A choice's label for the stored value, item by item for a list. */
function optionText(field: FieldSpec, value: unknown): string {
  const label = (item: unknown) =>
    field.options.find((o) => o.raw === item)?.label;
  if (Array.isArray(value) && field.options.length > 0) {
    return value.map((item) => label(item) ?? display(item)).join(", ");
  }
  return label(value) ?? display(value);
}

/** The settings as the schema labels them; secrets are never shown here. */
function Configuration({
  api,
  profile,
  providerName,
}: Readonly<{
  api: ProfileApi;
  profile: Profile;
  providerName: string;
}>): JSX.Element {
  const settings = useQuery(api.settings(profile.id));
  const form = useQuery(api.form(profile.providerId));
  const rows = useMemo(() => {
    if (!settings.data || !form.data?.schema) {
      return [];
    }
    return settingRows(
      resolveSchema(form.data.schema, settings.data.values),
      settings.data.values,
    ).filter((row) => row.key !== api.texts.nameField);
  }, [api, settings.data, form.data]);

  if (settings.isPending || form.isPending) {
    return (
      <Skeleton label="Loading the configuration">
        <SkeletonText lines={5} />
      </Skeleton>
    );
  }
  const error = settings.error ?? form.error;
  if (error) {
    return (
      <InlineAlert
        title="Could not load the configuration"
        onRetry={() => {
          void settings.refetch();
          void form.refetch();
        }}
      >
        {error instanceof ApiError ? error.message : null}
      </InlineAlert>
    );
  }
  return (
    <dl>
      <Row label="Provider" value={providerName} />
      {rows.map(({ key, label, field, value, sensitive }) => (
        <Row
          key={key}
          label={label}
          value={
            sensitive
              ? value
                ? "Stored encrypted"
                : "—"
              : optionText(field, value)
          }
        />
      ))}
    </dl>
  );
}

// Not every credential is marked `format: password` (Vertex AI's and Document
// AI's service-account JSON are not), so names are read too.
const SENSITIVE_WORD = /credential|secret|password|private/i;
const SENSITIVE_SUFFIX = /(?:^|_)(?:key|token)$/i;

const isSensitive = (field: Readonly<{ kind: string; name: string }>) =>
  field.kind === "secret" ||
  SENSITIVE_WORD.test(field.name) ||
  SENSITIVE_SUFFIX.test(field.name);

/** A profile's details, with Edit and Delete for those who may (L05, C05). */
export function ProfileDrawer({
  api,
  profile,
  open,
  onOpenChange,
  permissions,
  onEdit,
  onDelete,
  children,
}: ProfileDrawerProps): JSX.Element {
  const providers = useQuery(api.providers());
  const providerName =
    providers.data?.find((p) => p.id === profile.providerId)?.name ??
    normaliseProviderName(profile.providerId, profile.providerId.split("|")[0]);
  const mayEdit = permissions.canEdit(profile);
  const mayDelete = permissions.canDelete(profile);
  return (
    <Drawer
      open={open}
      onOpenChange={onOpenChange}
      title={profile.name}
      description={providerName}
      data-testid="profile-drawer"
      leading={
        <ProviderLogo
          provider={profile.providerId}
          name={providerName}
          icon={profile.icon}
          decorative
        />
      }
      actions={
        mayEdit || mayDelete ? (
          <>
            {mayEdit && (
              <Button size="lg" onClick={() => onEdit(profile)}>
                Edit {api.texts.noun}
              </Button>
            )}
            {mayDelete && (
              <Button
                size="lg"
                variant="outline"
                className="ui:mr-auto ui:text-destructive"
                onClick={() => onDelete(profile)}
              >
                Delete {api.texts.noun}
              </Button>
            )}
          </>
        ) : undefined
      }
    >
      <DrawerSection>
        <TestStatus status={profile.testStatus} />
      </DrawerSection>
      {children}
      <DrawerSection title="Configuration">
        {/* Adapter settings are readable by owners and admins only. */}
        {mayEdit ? (
          <Configuration
            api={api}
            profile={profile}
            providerName={providerName}
          />
        ) : (
          <dl>
            <Row label="Provider" value={providerName} />
          </dl>
        )}
      </DrawerSection>
      <DrawerSection title="About">
        <dl>
          <Row label="Owner" value={profile.createdByEmail ?? "—"} />
          <Row label="Created" value={formatDate(profile.createdAt)} />
          <Row label="Modified" value={formatDate(profile.modifiedAt)} />
        </dl>
      </DrawerSection>
    </Drawer>
  );
}
