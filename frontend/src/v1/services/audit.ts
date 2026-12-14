import { queryOptions } from "@tanstack/react-query";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";
import {
  type Page,
  type PageParams,
  pageQuery,
  previousPageOfList,
} from "./page";

/*
 * The platform audit log (PB-T01, backend/platform_audit/README.md): admin
 * only, so members and API keys get a 403.
 */

export type AuditActorType = "user" | "api_key" | "system";

export type AuditActor = Readonly<{
  /** Null once the user is deleted; `email` and `name` survive. */
  id: number | null;
  email: string;
  name: string;
  type: AuditActorType;
  key_id: string;
  key_name: string;
}>;

export type AuditTarget = Readonly<{ type: string; id: string; name: string }>;

/** Only what changed; a create has only `after`, a delete only `before`. */
export type AuditChanges = Readonly<{
  before?: Readonly<Record<string, unknown>>;
  after?: Readonly<Record<string, unknown>>;
}>;

export type AuditEvent = Readonly<{
  id: string;
  occurred_at: string;
  actor: AuditActor;
  action: string;
  action_label: string;
  target: AuditTarget;
  summary: string;
  changes: AuditChanges;
  request_id: string;
}>;

export type AuditEventPage = Page<AuditEvent> &
  Readonly<{ retention_days: number }>;

/** One entry of the action vocabulary; cloud deployments register more. */
export type AuditAction = Readonly<{
  key: string;
  label: string;
  category: string;
}>;

/** The filters the list and the export share. */
export type AuditFilters = Readonly<{
  /** Any of these action keys; empty is every action. */
  actions?: readonly string[];
  /** Actor e-mail. */
  actor?: string;
  /** Inclusive start, ISO datetime. Without it the window starts at the retention cutoff. */
  from?: string;
  /** Inclusive end, ISO datetime. */
  to?: string;
  search?: string;
}>;

export type ListAuditEventsParams = AuditFilters & PageParams;

// `action` repeats; axios would send `action[]=` for an array.
function filterParams(filters: AuditFilters): URLSearchParams {
  const params = new URLSearchParams();
  for (const action of filters.actions ?? []) {
    params.append("action", action);
  }
  const single = {
    actor: filters.actor,
    from: filters.from,
    to: filters.to,
    search: filters.search,
  };
  for (const [name, value] of Object.entries(single)) {
    if (value) {
      params.set(name, value);
    }
  }
  return params;
}

/** `GET platform/audit/`: a page of events, newest first. */
export async function listAuditEvents(
  params: ListAuditEventsParams,
  { signal, org }: RequestOptions = {},
): Promise<AuditEventPage> {
  const query = filterParams(params);
  const { page, page_size } = pageQuery(params);
  query.set("page", String(page));
  query.set("page_size", String(page_size));
  const { data } = await http.get<AuditEventPage>(
    orgPath("/platform/audit/", org),
    { params: query, signal },
  );
  return data;
}

/** `GET platform/audit/actions/`: the action vocabulary. */
export async function listAuditActions({
  signal,
  org,
}: RequestOptions = {}): Promise<readonly AuditAction[]> {
  const { data } = await http.get<AuditAction[]>(
    orgPath("/platform/audit/actions/", org),
    { signal },
  );
  return data;
}

/** `GET platform/audit/actors/`: everyone with an event inside the retention window. */
export async function listAuditActors({
  signal,
  org,
}: RequestOptions = {}): Promise<readonly AuditActor[]> {
  const { data } = await http.get<AuditActor[]>(
    orgPath("/platform/audit/actors/", org),
    { signal },
  );
  return data;
}

export type AuditExport = Readonly<{ blob: Blob; filename: string }>;

const FALLBACK_FILENAME = "platform_audit.csv";

function filenameOf(disposition: unknown): string {
  if (typeof disposition !== "string") {
    return FALLBACK_FILENAME;
  }
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  return match?.[1] ?? FALLBACK_FILENAME;
}

/**
 * `GET platform/audit/export/`: the same filters as a CSV. More than 10,000
 * matching events is a 413 (`export_too_large`).
 */
export async function exportAuditEvents(
  filters: AuditFilters,
  { signal, org }: RequestOptions = {},
): Promise<AuditExport> {
  const response = await http.get<Blob>(
    orgPath("/platform/audit/export/", org),
    { params: filterParams(filters), responseType: "blob", signal },
  );
  return {
    blob: response.data,
    filename: filenameOf(response.headers["content-disposition"]),
  };
}

// The vocabulary and the actors change rarely; one read per visit is enough.
const VOCABULARY_STALE_MS = 5 * 60 * 1000;

export const auditKeys = {
  all: () => [currentOrganizationId(), "audit"] as const,
  page: (params: ListAuditEventsParams) =>
    [...auditKeys.all(), "page", params] as const,
  actions: () => [...auditKeys.all(), "list", "actions"] as const,
  actors: () => [...auditKeys.all(), "list", "actors"] as const,
};

export const auditQueries = {
  // The previous page stays on screen while the next one loads.
  page: (params: ListAuditEventsParams) => {
    const queryKey = auditKeys.page(params);
    return queryOptions({
      queryKey,
      queryFn: ({ queryKey: [org], signal }) =>
        listAuditEvents(params, { signal, org }),
      placeholderData: previousPageOfList(queryKey),
    });
  },
  actions: () =>
    queryOptions({
      queryKey: auditKeys.actions(),
      queryFn: ({ queryKey: [org], signal }) =>
        listAuditActions({ signal, org }),
      staleTime: VOCABULARY_STALE_MS,
    }),
  actors: () =>
    queryOptions({
      queryKey: auditKeys.actors(),
      queryFn: ({ queryKey: [org], signal }) =>
        listAuditActors({ signal, org }),
      staleTime: VOCABULARY_STALE_MS,
    }),
};
