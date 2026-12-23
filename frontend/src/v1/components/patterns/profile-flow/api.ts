/*
 * The one place where adapters and connectors differ. Every view of the
 * flow goes through `profileApi(target)`, so the views never branch on kind.
 */

import type { UseQueryOptions } from "@tanstack/react-query";
import type { JsonSchema } from "@v1/components/patterns/schema-form";
import {
  type Adapter,
  type AdapterDetail,
  adapterKeys,
  createAdapter,
  deleteAdapter,
  getAdapter,
  getAdapterSchema,
  listAdapterProviders,
  listAdapters,
  testAdapter,
  updateAdapter,
} from "@v1/services/adapters";
import {
  type Connector,
  type ConnectorDetail,
  type ConnectorMode,
  connectorKeys,
  createConnector,
  deleteConnector,
  getConnector,
  getConnectorSchema,
  listConnectorProviders,
  listConnectors,
  testConnector,
  updateConnector,
} from "@v1/services/connectors";
import { ApiError } from "@v1/services/errors";
import { isNoOpProvider, normaliseProviderName } from "./providers";
import type {
  Profile,
  ProfileSettings,
  ProfileTarget,
  ProfileTexts,
  Provider,
  ProviderForm,
} from "./types";

/** File systems and databases: the connectors a settings list offers, as v0. */
export const DEFAULT_CONNECTOR_MODES: readonly ConnectorMode[] = [
  "FILESYSTEM",
  "DATABASE",
];

const ADAPTER_NOUNS = {
  LLM: "LLM profile",
  EMBEDDING: "embedding profile",
  VECTOR_DB: "vector DB",
  X2TEXT: "text extractor",
  OCR: "OCR profile",
} as const;

export function profileTexts(target: ProfileTarget): ProfileTexts {
  if (target.kind === "connector") {
    return {
      noun: "connector",
      nameField: "connectorName",
      capability: "create_connectors",
    };
  }
  return {
    noun: ADAPTER_NOUNS[target.adapterType],
    nameField: "adapter_name",
    capability:
      target.adapterType === "LLM"
        ? "create_llm_adapters"
        : "create_other_adapters",
  };
}

function fromAdapter(row: Adapter): Profile {
  return {
    id: row.id,
    name: row.adapter_name,
    providerId: row.adapter_id,
    icon: row.icon,
    testStatus: row.last_test_status ?? "never_tested",
    testedAt: row.last_tested_at ?? null,
    isOwner: row.is_owner,
    createdByEmail: row.created_by_email ?? null,
    createdAt: row.created_at,
    modifiedAt: row.modified_at,
    provisioned: row.is_friction_less ?? false,
    deprecated: row.is_deprecated ?? false,
  };
}

function fromConnector(row: Connector): Profile {
  return {
    id: row.id,
    name: row.connector_name,
    providerId: row.connector_id,
    icon: row.icon,
    testStatus: row.last_test_status ?? "never_tested",
    testedAt: row.last_tested_at ?? null,
    isOwner: row.is_owner,
    createdByEmail: row.created_by_email ?? null,
    createdAt: row.created_at,
    modifiedAt: row.modified_at,
  };
}

function adapterSettings(detail: AdapterDetail): ProfileSettings {
  return {
    profile: fromAdapter(detail),
    values: { ...detail.adapter_metadata, adapter_name: detail.adapter_name },
  };
}

function connectorSettings(detail: ConnectorDetail): ProfileSettings {
  return {
    profile: fromConnector(detail),
    values: {
      ...detail.connector_metadata,
      connectorName: detail.connector_name,
    },
  };
}

const toProvider = (p: {
  id: string;
  name: string;
  description: string;
  icon: string;
}): Provider => ({
  id: p.id,
  name: normaliseProviderName(p.id, p.name),
  description: p.description,
  icon: p.icon,
});

const visible = (p: { id: string; name: string }) =>
  !isNoOpProvider(p.id, p.name);

const asSchema = (value: unknown): JsonSchema | null =>
  value && typeof value === "object" && Object.keys(value).length > 0
    ? (value as JsonSchema)
    : null;

/** What a test or save sends: the values, plus the sign-in key of an OAuth connector. */
export type SaveInput = Readonly<{
  providerId: string;
  values: Readonly<Record<string, unknown>>;
  oauthKey?: string;
}>;

export type TestOutcome =
  | Readonly<{ ok: true }>
  | Readonly<{
      ok: false;
      cause: string;
      requestId?: string;
      /** The OAuth sign-in it used has expired: sign in again. */
      signInExpired?: boolean;
    }>;

/** The server's answer to an OAuth key whose sign-in has expired (408). */
export function isSignInExpired(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 408;
}

/** A failed test's cause, as the server words it. */
// Connector test errors arrive wrapped in a Markdown code fence.
const unfence = (text: string) => text.replaceAll(/`{3}\w*/g, "").trim();

export function testFailure(error: unknown): TestOutcome {
  if (error instanceof ApiError) {
    return {
      ok: false,
      cause: unfence(error.message),
      requestId: error.requestId,
      signInExpired: isSignInExpired(error) || undefined,
    };
  }
  return {
    ok: false,
    cause: error instanceof Error ? error.message : "The test did not finish.",
  };
}

/** A delete the server refused because the profile is in use (409). */
export function isInUse(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 409;
}

/** A flow query: one shape for adapters and connectors, keyed under the service's keys. */
export type FlowQuery<T> = UseQueryOptions<T, Error, T, readonly unknown[]>;

function flowQuery<T>(
  queryKey: readonly [string, ...unknown[]],
  load: (org: string, signal: AbortSignal) => Promise<T>,
  staleTime?: number,
): FlowQuery<T> {
  return {
    queryKey,
    // Each query fetches for the org in its key.
    queryFn: ({ queryKey: [org], signal }) => load(org as string, signal),
    staleTime,
  };
}

// The catalogue and the schemas change only with a deploy.
const STATIC = Number.POSITIVE_INFINITY;

export type ProfileApi = Readonly<{
  texts: ProfileTexts;
  /** Invalidate this to refresh every list, detail and picker of the kind. */
  allKey: () => readonly unknown[];
  list: () => FlowQuery<Profile[]>;
  providers: () => FlowQuery<Provider[]>;
  form: (providerId: string) => FlowQuery<ProviderForm>;
  settings: (id: string) => FlowQuery<ProfileSettings>;
  test: (input: SaveInput) => Promise<TestOutcome>;
  create: (input: SaveInput) => Promise<Profile>;
  update: (id: string, input: SaveInput) => Promise<Profile>;
  remove: (id: string) => Promise<void>;
}>;

// Keys extend the services' keys, so invalidating `allKey()` refreshes these too.
function listQuery(target: ProfileTarget): FlowQuery<Profile[]> {
  if (target.kind === "adapter") {
    const params = { adapterType: target.adapterType };
    return flowQuery(
      [...adapterKeys.list(params), "profiles"],
      async (org, signal) =>
        (await listAdapters(params, { signal, org })).map(fromAdapter),
    );
  }
  const modes = target.modes ?? DEFAULT_CONNECTOR_MODES;
  return flowQuery(
    [...connectorKeys.list({}), "profiles", modes],
    async (org, signal) =>
      (await listConnectors({}, { signal, org }))
        .filter(
          (row) =>
            row.connector_mode === null || modes.includes(row.connector_mode),
        )
        .map(fromConnector),
  );
}

function providersQuery(target: ProfileTarget): FlowQuery<Provider[]> {
  if (target.kind === "adapter") {
    const { adapterType } = target;
    return flowQuery(
      [...adapterKeys.providers(adapterType), "visible"],
      async (org, signal) =>
        (await listAdapterProviders(adapterType, { signal, org }))
          .filter(visible)
          .map(toProvider),
      STATIC,
    );
  }
  const modes = target.modes ?? DEFAULT_CONNECTOR_MODES;
  return flowQuery(
    [...connectorKeys.providers(), "visible", modes],
    async (org, signal) =>
      (await listConnectorProviders(undefined, { signal, org }))
        .filter((row) => modes.includes(row.connector_mode) && visible(row))
        .map(toProvider),
    STATIC,
  );
}

function formQuery(
  target: ProfileTarget,
  providerId: string,
): FlowQuery<ProviderForm> {
  if (target.kind === "adapter") {
    return flowQuery<ProviderForm>(
      [...adapterKeys.schema(providerId), "form"],
      async (org, signal) => {
        const data = await getAdapterSchema(providerId, { signal, org });
        return { schema: asSchema(data.json_schema), oauthBackend: null };
      },
      STATIC,
    );
  }
  return flowQuery<ProviderForm>(
    [...connectorKeys.schema(providerId), "form"],
    async (org, signal) => {
      const data = await getConnectorSchema(providerId, { signal, org });
      return {
        schema: asSchema(data.json_schema),
        oauthBackend:
          data.oauth && data.python_social_auth_backend
            ? data.python_social_auth_backend
            : null,
      };
    },
    STATIC,
  );
}

function settingsQuery(
  target: ProfileTarget,
  id: string,
): FlowQuery<ProfileSettings> {
  return target.kind === "adapter"
    ? flowQuery([...adapterKeys.detail(id), "settings"], async (org, signal) =>
        adapterSettings(await getAdapter(id, { signal, org })),
      )
    : flowQuery(
        [...connectorKeys.detail(id), "settings"],
        async (org, signal) =>
          connectorSettings(await getConnector(id, { signal, org })),
      );
}

const nameOf = (values: Readonly<Record<string, unknown>>, field: string) =>
  typeof values[field] === "string" ? (values[field] as string).trim() : "";

/** The server's `connector_name` errors, under the form's `connectorName`. */
async function withFormNames<T>(save: Promise<T>): Promise<T> {
  try {
    return await save;
  } catch (error) {
    if (!(error instanceof ApiError) || !error.fieldErrors.connector_name) {
      throw error;
    }
    const { connector_name, ...rest } = error.fieldErrors;
    throw new ApiError({
      kind: error.kind,
      message: error.message,
      status: error.status,
      fieldErrors: { ...rest, connectorName: connector_name },
      formErrors: error.formErrors,
      requestId: error.requestId,
      cause: error.cause,
    });
  }
}

/** The typed bridge from the flow's views to the adapter or connector services. */
export function profileApi(target: ProfileTarget): ProfileApi {
  const texts = profileTexts(target);
  const common = {
    texts,
    list: () => listQuery(target),
    providers: () => providersQuery(target),
    form: (providerId: string) => formQuery(target, providerId),
    settings: (id: string) => settingsQuery(target, id),
  };

  if (target.kind === "adapter") {
    const { adapterType } = target;
    // The test reads `adapter_name` from the metadata, so it stays in.
    const body = ({ providerId, values }: SaveInput) => ({
      adapter_id: providerId,
      adapter_type: adapterType,
      adapter_name: nameOf(values, "adapter_name"),
      adapter_metadata: values,
    });
    return {
      ...common,
      allKey: () => adapterKeys.all(),
      test: async (input) => {
        try {
          const { adapter_name: _, ...rest } = body(input);
          const { is_valid } = await testAdapter(rest);
          return is_valid
            ? { ok: true }
            : {
                ok: false,
                cause: "The provider did not accept these settings.",
              };
        } catch (error) {
          return testFailure(error);
        }
      },
      create: async (input) => fromAdapter(await createAdapter(body(input))),
      update: async (id, input) =>
        fromAdapter(await updateAdapter(id, body(input))),
      remove: (id) => deleteAdapter(id),
    };
  }

  const body = ({ providerId, values }: SaveInput) => {
    const { connectorName: _, ...metadata } = values;
    return {
      connector_id: providerId,
      connector_name: nameOf(values, "connectorName"),
      connector_metadata: metadata,
    };
  };
  return {
    ...common,
    allKey: () => connectorKeys.all(),
    test: async (input) => {
      try {
        const { connector_name: _, ...rest } = body(input);
        const { is_valid } = await testConnector(rest, {
          oauthKey: input.oauthKey,
        });
        return is_valid
          ? { ok: true }
          : { ok: false, cause: "The connector could not reach its source." };
      } catch (error) {
        return testFailure(error);
      }
    },
    create: async (input) =>
      fromConnector(
        await withFormNames(
          createConnector(body(input), { oauthKey: input.oauthKey }),
        ),
      ),
    update: async (id, input) =>
      fromConnector(
        await withFormNames(
          updateConnector(id, body(input), { oauthKey: input.oauthKey }),
        ),
      ),
    remove: (id) => deleteConnector(id),
  };
}
