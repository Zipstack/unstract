import { queryOptions } from "@tanstack/react-query";
import { type Adapter, type AdapterType, adapterKeys } from "./adapters";
import { http, orgPath, type RequestOptions } from "./http";

/*
 * The signed-in user's default profiles (`adapter/default_triad/`): one LLM,
 * embedding, vector DB and text extractor that new work starts from. They
 * are per user, in every distribution.
 */

export const DEFAULT_SLOTS = [
  "llm",
  "embedding",
  "vector_db",
  "x2text",
] as const;
export type DefaultSlot = (typeof DEFAULT_SLOTS)[number];

/** The adapter type each slot holds. */
export const SLOT_ADAPTER_TYPE = {
  llm: "LLM",
  embedding: "EMBEDDING",
  vector_db: "VECTOR_DB",
  x2text: "X2TEXT",
} as const satisfies Record<DefaultSlot, AdapterType>;

/** The profile id in each slot, or null when none is set. */
export type DefaultProfiles = Readonly<Record<DefaultSlot, string | null>>;

/** A row of `GET adapter/?with_usage=true`: the list row plus what a picker shows. */
export type DefaultCandidate = Adapter &
  Readonly<{
    /** The model the profile calls; LLM and embedding profiles that name one. */
    model?: string;
    used_in_count: number;
    /** Its provider is retired; it can no longer be chosen. */
    is_deprecated?: boolean;
  }>;

// GET answers `{}` for a user who never set one, else the model's columns.
type TriadReply = Partial<
  Record<`default_${DefaultSlot}_adapter`, string | null>
>;

/** `GET adapter/default_triad/`. */
export async function getDefaultProfiles({
  signal,
  org,
}: RequestOptions = {}): Promise<DefaultProfiles> {
  const { data } = await http.get<TriadReply | null>(
    orgPath("/adapter/default_triad/", org),
    { signal },
  );
  const reply = data ?? {};
  return {
    llm: reply.default_llm_adapter ?? null,
    embedding: reply.default_embedding_adapter ?? null,
    vector_db: reply.default_vector_db_adapter ?? null,
    x2text: reply.default_x2text_adapter ?? null,
  };
}

/**
 * `POST adapter/default_triad/` with only this slot: the backend keeps the
 * slots it is not sent. A slot cannot be cleared.
 */
export async function setDefaultProfile(
  slot: DefaultSlot,
  profileId: string,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.post(
    orgPath("/adapter/default_triad/", org),
    { [`${slot}_default`]: profileId },
    { signal },
  );
}

/** `GET adapter/?adapter_type=&with_usage=true`: the profiles a slot can hold. */
export async function listDefaultCandidates(
  adapterType: AdapterType,
  { signal, org }: RequestOptions = {},
): Promise<DefaultCandidate[]> {
  const { data } = await http.get<DefaultCandidate[]>(
    orgPath("/adapter/", org),
    { params: { adapter_type: adapterType, with_usage: true }, signal },
  );
  return data;
}

// SEAM: P2-T05 #2604 (services/adapters.ts adds this as listAdapterProviders; delete it here then)
/** A provider of `GET supported_adapters/`. */
export type AdapterProvider = Readonly<{
  id: string;
  name: string;
  description: string;
  icon: string;
  adapter_type: AdapterType;
}>;

// SEAM: P2-T05 #2604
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

/**
 * Query keys, under the adapters' keys, so saving, editing or deleting a
 * profile (which invalidates `adapterKeys.all()`) refreshes them too.
 */
export const defaultKeys = {
  profiles: () => [...adapterKeys.all(), "defaults"] as const,
  candidates: (adapterType: AdapterType) =>
    [...adapterKeys.all(), "default-candidates", adapterType] as const,
};

export const defaultQueries = {
  profiles: () =>
    queryOptions({
      queryKey: defaultKeys.profiles(),
      queryFn: ({ queryKey: [org], signal }) =>
        getDefaultProfiles({ signal, org }),
    }),
  candidates: (adapterType: AdapterType) =>
    queryOptions({
      queryKey: defaultKeys.candidates(adapterType),
      queryFn: ({ queryKey: [org], signal }) =>
        listDefaultCandidates(adapterType, { signal, org }),
    }),
};
