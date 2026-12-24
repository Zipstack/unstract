import { queryOptions } from "@tanstack/react-query";
import type { TestResult, TestStatus } from "./adapters";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/* Connectors (file systems, databases) in the current organisation. */

/** The catalogue's `connector_mode` values. */
export type ConnectorMode =
  | "UNKNOWN"
  | "FILESYSTEM"
  | "DATABASE"
  | "API"
  | "MANUAL_REVIEW";

/** A row of `GET connector/`; the fields v1 reads. */
export type Connector = Readonly<{
  id: string;
  connector_id: string;
  connector_name: string;
  connector_mode: ConnectorMode | null;
  icon: string;
  created_at: string;
  modified_at: string;
  is_owner?: boolean;
  created_by_email?: string | null;
  last_test_status?: TestStatus;
  last_tested_at?: string | null;
}>;

/** `GET connector/<id>/`: the row plus its decrypted settings. */
export type ConnectorDetail = Connector &
  Readonly<{ connector_metadata: Readonly<Record<string, unknown>> }>;

/** One provider of `GET supported_connectors/`. */
export type ConnectorProvider = Readonly<{
  id: string;
  name: string;
  description: string;
  icon: string;
  can_read: boolean;
  can_write: boolean;
  connector_mode: ConnectorMode;
}>;

/**
 * `GET connector_schema/`. `oauth` connectors sign in through
 * `python_social_auth_backend`; Unstract Cloud Storage has no schema (`{}`).
 */
export type ConnectorSchema = Readonly<{
  oauth?: boolean;
  python_social_auth_backend?: string;
  json_schema?: Readonly<Record<string, unknown>>;
}>;

export type ConnectorInput = Readonly<{
  connector_id: string;
  connector_name: string;
  connector_metadata: Readonly<Record<string, unknown>>;
}>;

/** An OAuth sign-in's cache key; the server swaps it for the tokens it holds. */
export type OAuthOption = Readonly<{ oauthKey?: string }>;

export type ListConnectorsParams = Readonly<{
  connectorMode?: ConnectorMode;
  search?: string;
}>;

/** `GET connector/`, unpaged. */
export async function listConnectors(
  params: ListConnectorsParams,
  { signal, org }: RequestOptions = {},
): Promise<Connector[]> {
  const { data } = await http.get<Connector[]>(orgPath("/connector/", org), {
    params: { connector_mode: params.connectorMode, search: params.search },
    signal,
  });
  return data;
}

/** `GET supported_connectors/`. */
export async function listConnectorProviders(
  connectorMode: ConnectorMode | undefined,
  { signal, org }: RequestOptions = {},
): Promise<ConnectorProvider[]> {
  const { data } = await http.get<ConnectorProvider[]>(
    orgPath("/supported_connectors/", org),
    { params: { connector_mode: connectorMode }, signal },
  );
  return data;
}

/** `GET connector_schema/?id=`. */
export async function getConnectorSchema(
  connectorId: string,
  { signal, org }: RequestOptions = {},
): Promise<ConnectorSchema> {
  const { data } = await http.get<ConnectorSchema>(
    orgPath("/connector_schema/", org),
    { params: { id: connectorId }, signal },
  );
  return data;
}

/** `GET connector/<id>/`. */
export async function getConnector(
  id: string,
  { signal, org }: RequestOptions = {},
): Promise<ConnectorDetail> {
  const { data } = await http.get<ConnectorDetail>(
    orgPath(`/connector/${encodeURIComponent(id)}/`, org),
    { signal },
  );
  return data;
}

/**
 * `POST test_connectors/`: tests settings that are not saved yet. The OAuth
 * key travels inside the metadata here; the server tests the settings together
 * with the cached tokens.
 */
export async function testConnector(
  input: Omit<ConnectorInput, "connector_name">,
  { oauthKey, signal, org }: RequestOptions & OAuthOption = {},
): Promise<TestResult> {
  const connector_metadata = oauthKey
    ? { ...input.connector_metadata, "oauth-key": oauthKey }
    : input.connector_metadata;
  const { data } = await http.post<TestResult>(
    orgPath("/test_connectors/", org),
    { connector_id: input.connector_id, connector_metadata },
    { signal },
  );
  return data;
}

// Create and update take the OAuth key as a query parameter, not in the body.
const oauthParams = (oauthKey: string | undefined) =>
  oauthKey ? { "oauth-key": oauthKey } : undefined;

/** `POST connector/`. */
export async function createConnector(
  input: ConnectorInput,
  { oauthKey, signal, org }: RequestOptions & OAuthOption = {},
): Promise<ConnectorDetail> {
  const { data } = await http.post<ConnectorDetail>(
    orgPath("/connector/", org),
    input,
    { params: oauthParams(oauthKey), signal },
  );
  return data;
}

/** `PATCH connector/<id>/`; the metadata sent replaces the stored one. */
export async function updateConnector(
  id: string,
  input: ConnectorInput,
  { oauthKey, signal, org }: RequestOptions & OAuthOption = {},
): Promise<ConnectorDetail> {
  const { data } = await http.patch<ConnectorDetail>(
    orgPath(`/connector/${encodeURIComponent(id)}/`, org),
    input,
    { params: oauthParams(oauthKey), signal },
  );
  return data;
}

/** `DELETE connector/<id>/`; a connector in use rejects with a 409 that says so. */
export async function deleteConnector(
  id: string,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.delete(orgPath(`/connector/${encodeURIComponent(id)}/`, org), {
    signal,
  });
}

/** Query keys: `[org, "connectors", "list" | "detail" | "providers" | "schema", …]`. */
export const connectorKeys = {
  all: () => [currentOrganizationId(), "connectors"] as const,
  list: (params: ListConnectorsParams) =>
    [...connectorKeys.all(), "list", params] as const,
  detail: (id: string) => [...connectorKeys.all(), "detail", id] as const,
  providers: (connectorMode?: ConnectorMode) =>
    [...connectorKeys.all(), "providers", connectorMode ?? "all"] as const,
  schema: (connectorId: string) =>
    [...connectorKeys.all(), "schema", connectorId] as const,
};

export const connectorQueries = {
  list: (params: ListConnectorsParams) =>
    queryOptions({
      queryKey: connectorKeys.list(params),
      queryFn: ({ queryKey: [org], signal }) =>
        listConnectors(params, { signal, org }),
    }),
  detail: (id: string) =>
    queryOptions({
      queryKey: connectorKeys.detail(id),
      queryFn: ({ queryKey: [org], signal }) =>
        getConnector(id, { signal, org }),
    }),
  providers: (connectorMode?: ConnectorMode) =>
    queryOptions({
      queryKey: connectorKeys.providers(connectorMode),
      queryFn: ({ queryKey: [org], signal }) =>
        listConnectorProviders(connectorMode, { signal, org }),
      staleTime: Number.POSITIVE_INFINITY,
    }),
  schema: (connectorId: string) =>
    queryOptions({
      queryKey: connectorKeys.schema(connectorId),
      queryFn: ({ queryKey: [org], signal }) =>
        getConnectorSchema(connectorId, { signal, org }),
      staleTime: Number.POSITIVE_INFINITY,
    }),
};
