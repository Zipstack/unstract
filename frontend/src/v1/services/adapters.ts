import { queryOptions } from "@tanstack/react-query";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";
import {
  type Page,
  type PageParams,
  pageQuery,
  previousPageOfList,
} from "./page";

/* Adapters (LLM, embedding, vector DB, text extractor, OCR) in the current organisation. */

export const ADAPTER_TYPES = [
  "LLM",
  "EMBEDDING",
  "VECTOR_DB",
  "X2TEXT",
  "OCR",
] as const;
export type AdapterType = (typeof ADAPTER_TYPES)[number];

/** A profile's last connection test, as the backend records it. */
export type TestStatus = "connected" | "failed" | "never_tested";

/** A row of `GET adapter/`; the fields v1 reads. */
export type Adapter = Readonly<{
  id: string;
  adapter_id: string;
  adapter_name: string;
  adapter_type: AdapterType;
  description: string | null;
  icon: string;
  created_at: string;
  modified_at: string;
  /** List rows only; the detail leaves it out. */
  is_owner?: boolean;
  created_by_email?: string | null;
  last_test_status?: TestStatus;
  last_tested_at?: string | null;
  /** Unstract-provisioned: no one may open or change it; any member may delete it. */
  is_friction_less?: boolean;
  /** Its provider is retired: it can no longer be edited. */
  is_deprecated?: boolean;
}>;

/** `GET adapter/<id>/`: the row plus its decrypted settings. Owners and admins only. */
export type AdapterDetail = Adapter &
  Readonly<{ adapter_metadata: Readonly<Record<string, unknown>> }>;

/** One provider of `GET supported_adapters/`. */
export type AdapterProvider = Readonly<{
  id: string;
  name: string;
  description: string;
  icon: string;
  adapter_type: AdapterType;
}>;

/** `GET adapter_schema/`: the provider's JSON schema. */
export type AdapterSchema = Readonly<{
  json_schema: Readonly<Record<string, unknown>>;
}>;

/** `POST test_adapters/` or `test_connectors/`; a provider error rejects instead. */
export type TestResult = Readonly<{ is_valid: boolean }>;

export type AdapterInput = Readonly<{
  adapter_id: string;
  adapter_type: AdapterType;
  adapter_name: string;
  /** The schema form's values; `adapter_name` stays in them, as the test reads it there. */
  adapter_metadata: Readonly<Record<string, unknown>>;
}>;

export type ListAdaptersParams = Readonly<{
  adapterType: AdapterType;
  search?: string;
}>;

export type ListAdaptersPageParams = ListAdaptersParams & PageParams;

/** A page of adapters; the endpoint adds the failing count across all pages. */
export type AdapterPage = Page<Adapter> & Readonly<{ failing_count: number }>;

const filterQuery = (params: ListAdaptersParams) => ({
  adapter_type: params.adapterType,
  search: params.search,
});

/** `GET /api/v1/unstract/<org>/adapter/`, unpaged. */
export async function listAdapters(
  params: ListAdaptersParams,
  { signal, org }: RequestOptions = {},
): Promise<Adapter[]> {
  const { data } = await http.get<Adapter[]>(orgPath("/adapter/", org), {
    params: filterQuery(params),
    signal,
  });
  return data;
}

/** The same list, one page at a time. */
export async function listAdaptersPage(
  params: ListAdaptersPageParams,
  { signal, org }: RequestOptions = {},
): Promise<AdapterPage> {
  const { data } = await http.get<AdapterPage>(orgPath("/adapter/", org), {
    params: { ...filterQuery(params), ...pageQuery(params) },
    signal,
  });
  return data;
}

/** `GET supported_adapters/?adapter_type=`: the providers of one type. */
export async function listAdapterProviders(
  adapterType: AdapterType,
  { signal, org }: RequestOptions = {},
): Promise<AdapterProvider[]> {
  const { data } = await http.get<AdapterProvider[]>(
    orgPath("/supported_adapters/", org),
    { params: { adapter_type: adapterType }, signal },
  );
  return data;
}

/** `GET adapter_schema/?id=`. */
export async function getAdapterSchema(
  adapterId: string,
  { signal, org }: RequestOptions = {},
): Promise<AdapterSchema> {
  const { data } = await http.get<AdapterSchema>(
    orgPath("/adapter_schema/", org),
    { params: { id: adapterId }, signal },
  );
  return data;
}

/** `GET adapter/<id>/`. */
export async function getAdapter(
  id: string,
  { signal, org }: RequestOptions = {},
): Promise<AdapterDetail> {
  const { data } = await http.get<AdapterDetail>(
    orgPath(`/adapter/${encodeURIComponent(id)}/`, org),
    { signal },
  );
  return data;
}

/** `POST test_adapters/`: tests settings that are not saved yet. */
export async function testAdapter(
  input: Omit<AdapterInput, "adapter_name">,
  { signal, org }: RequestOptions = {},
): Promise<TestResult> {
  const { data } = await http.post<TestResult>(
    orgPath("/test_adapters/", org),
    input,
    { signal },
  );
  return data;
}

/** `POST adapter/`. */
export async function createAdapter(
  input: AdapterInput,
  { signal, org }: RequestOptions = {},
): Promise<AdapterDetail> {
  const { data } = await http.post<AdapterDetail>(
    orgPath("/adapter/", org),
    input,
    { signal },
  );
  return data;
}

/** `PATCH adapter/<id>/`; the metadata sent replaces the stored one. */
export async function updateAdapter(
  id: string,
  input: AdapterInput,
  { signal, org }: RequestOptions = {},
): Promise<AdapterDetail> {
  const { data } = await http.patch<AdapterDetail>(
    orgPath(`/adapter/${encodeURIComponent(id)}/`, org),
    input,
    { signal },
  );
  return data;
}

/** `DELETE adapter/<id>/`; a profile in use rejects with a 409 that says where. */
export async function deleteAdapter(
  id: string,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.delete(orgPath(`/adapter/${encodeURIComponent(id)}/`, org), {
    signal,
  });
}

/** Query keys: `[org, "adapters", "list" | "page" | "detail" | "providers" | "schema", …]`. */
export const adapterKeys = {
  all: () => [currentOrganizationId(), "adapters"] as const,
  list: (params: ListAdaptersParams) =>
    [...adapterKeys.all(), "list", params] as const,
  page: (params: ListAdaptersPageParams) =>
    [...adapterKeys.all(), "page", params] as const,
  detail: (id: string) => [...adapterKeys.all(), "detail", id] as const,
  providers: (adapterType: AdapterType) =>
    [...adapterKeys.all(), "providers", adapterType] as const,
  schema: (adapterId: string) =>
    [...adapterKeys.all(), "schema", adapterId] as const,
};

// Each query fetches for the org in its key, so rows never land under another org's key.
export const adapterQueries = {
  list: (params: ListAdaptersParams) =>
    queryOptions({
      queryKey: adapterKeys.list(params),
      queryFn: ({ queryKey: [org], signal }) =>
        listAdapters(params, { signal, org }),
    }),
  // The previous page stays on screen while the next one loads.
  page: (params: ListAdaptersPageParams) => {
    const queryKey = adapterKeys.page(params);
    return queryOptions({
      queryKey,
      queryFn: ({ queryKey: [org], signal }) =>
        listAdaptersPage(params, { signal, org }),
      placeholderData: previousPageOfList(queryKey),
    });
  },
  detail: (id: string) =>
    queryOptions({
      queryKey: adapterKeys.detail(id),
      queryFn: ({ queryKey: [org], signal }) => getAdapter(id, { signal, org }),
    }),
  // The catalogue and the schemas change only with a deploy.
  providers: (adapterType: AdapterType) =>
    queryOptions({
      queryKey: adapterKeys.providers(adapterType),
      queryFn: ({ queryKey: [org], signal }) =>
        listAdapterProviders(adapterType, { signal, org }),
      staleTime: Number.POSITIVE_INFINITY,
    }),
  schema: (adapterId: string) =>
    queryOptions({
      queryKey: adapterKeys.schema(adapterId),
      queryFn: ({ queryKey: [org], signal }) =>
        getAdapterSchema(adapterId, { signal, org }),
      staleTime: Number.POSITIVE_INFINITY,
    }),
};
