import type { QueryClient } from "@tanstack/react-query";
import type { UploadedDocument } from "@v1/services/promptDocuments";
import { createStore, type StoreApi } from "zustand/vanilla";

/** A file waiting for, or in, its upload. */
export type UploadRow = Readonly<{
  key: string;
  file: File;
  /** Bytes sent so far. */
  loaded: number;
  started: boolean;
}>;

export type QueuedUpload = UploadRow &
  Readonly<{
    /** Tells the panel that added the file. */
    onStored: (document: UploadedDocument) => void;
  }>;

/** What is under way for one tool's documents. */
export type DocumentWork = Readonly<{
  uploads: readonly QueuedUpload[];
  /** Stored names the list has not shown yet, because the refresh after the upload failed. */
  unlisted: readonly string[];
  /** Ids asked to index that have not finished. */
  indexing: ReadonlySet<string>;
}>;

const stores = new WeakMap<QueryClient, Map<string, StoreApi<DocumentWork>>>();

/**
 * A tool's uploads and index tasks. They go on when the Documents tab closes,
 * so they live beside the query cache: a panel that opens again shows them,
 * and refuses the names still queued.
 */
export function documentWork(
  queryClient: QueryClient,
  toolId: string,
): StoreApi<DocumentWork> {
  const tools = stores.get(queryClient) ?? new Map();
  stores.set(queryClient, tools);
  const existing = tools.get(toolId);
  if (existing) {
    return existing;
  }
  const store = createStore<DocumentWork>()(() => ({
    uploads: [],
    unlisted: [],
    indexing: new Set<string>(),
  }));
  tools.set(toolId, store);
  return store;
}
