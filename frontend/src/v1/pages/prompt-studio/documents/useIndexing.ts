import {
  type QueryClient,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { currentOrganizationId } from "@v1/services/context";
import { toApiError } from "@v1/services/errors";
import {
  type DocumentRef,
  fetchTaskStatus,
  indexPromptDocument,
  type PromptDocument,
  promptDocumentKeys,
  promptDocumentQueries,
  type TaskStatus,
} from "@v1/services/promptDocuments";
import { useCallback } from "react";
import { useStore } from "zustand";
import { defaultIndexStatus } from "./documentFacts";
import { documentWork } from "./documentWork";

export const INDEX_POLL_MS = 5000;
/** A task with no end after this is given up: the backend's own limit for one is an hour. */
export const INDEX_LIMIT_MS = 60 * 60_000;
/** A status or list read that has not answered by then is given up. */
const READ_TIMEOUT_MS = 30_000;
/**
 * Reads of the list after a task ends. A separate job writes the document's
 * new state, so the list is read until it shows the result, for two minutes.
 */
const RESULT_READS = 24;
/** Enough when the list may have nothing new to show. */
const UNCHANGED_READS = 3;

export type Indexing = Readonly<{
  /** Ids asked to index in this page load that have not finished. */
  ids: ReadonlySet<string>;
  request: (document: PromptDocument) => void;
}>;

const pause = (ms: number = INDEX_POLL_MS) =>
  new Promise<undefined>((resolve) => setTimeout(resolve, ms, undefined));

/** The document's state under the default profile, comparable with ===. */
function stateOf(document: PromptDocument | undefined): string {
  const status = document ? defaultIndexStatus(document) : undefined;
  return JSON.stringify([status?.status, status?.failure_reason]);
}

async function taskEnd(
  toolId: string,
  taskId: string,
  org: string,
): Promise<TaskStatus> {
  const deadline = Date.now() + INDEX_LIMIT_MS;
  while (Date.now() < deadline) {
    await pause();
    try {
      const status = await fetchTaskStatus(
        { toolId, taskId },
        { org, signal: AbortSignal.timeout(READ_TIMEOUT_MS) },
      );
      if (status !== "processing") {
        return status;
      }
    } catch (error) {
      const { kind } = toApiError(error);
      if (kind === "not_found" || kind === "forbidden") {
        break;
      }
      // Anything else says nothing about the task: ask again.
    }
  }
  return "processing";
}

/** Whether the list shows how the task ended; a repeated failure may look the same. */
function showsResult(
  ended: TaskStatus,
  before: PromptDocument,
  now: PromptDocument | undefined,
  reads: number,
): boolean {
  if (now === undefined) {
    return true;
  }
  const status = defaultIndexStatus(now)?.status;
  if (ended === "completed") {
    return status === "indexed";
  }
  return (
    stateOf(now) !== stateOf(before) ||
    (reads >= UNCHANGED_READS &&
      (ended === "processing" || status === "failed"))
  );
}

/** Follows an index task to its end, then refreshes what it may have changed. */
async function followIndexing(
  queryClient: QueryClient,
  toolId: string,
  document: PromptDocument,
  start: () => Promise<string>,
): Promise<void> {
  // Read now: the user may have left the page by the time the task ends.
  const org = currentOrganizationId();
  const documentId = document.document_id;
  const list = promptDocumentQueries.list(toolId);
  const extract = promptDocumentKeys.content({
    toolId,
    documentId,
    view: "EXTRACT",
  });
  const ended = await taskEnd(toolId, await start(), org);
  void queryClient.invalidateQueries({ queryKey: extract });
  for (let reads = 1; reads <= RESULT_READS; reads++) {
    if (reads > 1) {
      await pause();
    }
    const rows = await Promise.race([
      queryClient.fetchQuery({ ...list, staleTime: 0 }).catch(() => undefined),
      pause(READ_TIMEOUT_MS),
    ]);
    const now = rows?.find((row) => row.document_id === documentId);
    if (rows && showsResult(ended, document, now, reads)) {
      return;
    }
  }
}

/*
 * ponytail: the index result also arrives on the Prompt Studio socket
 * (`index_document`, owned by the run engine). Until the frame passes it on,
 * the task's status is polled. Then replace followIndexing with the socket's
 * ids; the frame invalidates the list and EXTRACT when a result arrives.
 */
export function useIndexing(toolId: string): Indexing {
  const queryClient = useQueryClient();
  const work = documentWork(queryClient, toolId);
  const ids = useStore(work, (state) => state.indexing);
  const { mutateAsync } = useMutation({
    // The row stays busy until it answers, so it must not wait for ever.
    mutationFn: (params: DocumentRef) =>
      indexPromptDocument(params, {
        signal: AbortSignal.timeout(INDEX_LIMIT_MS),
      }),
  });

  const request = useCallback(
    (document: PromptDocument) => {
      const id = document.document_id;
      if (work.getState().indexing.has(id)) {
        return;
      }
      work.setState(({ indexing }) => ({
        indexing: new Set([...indexing, id]),
      }));
      followIndexing(queryClient, toolId, document, () =>
        mutateAsync({ toolId, documentId: id }),
      )
        // Only the request can fail, and the mutation cache shows that.
        .catch(() => undefined)
        .finally(() =>
          work.setState(({ indexing }) => ({
            indexing: new Set([...indexing].filter((other) => other !== id)),
          })),
        );
    },
    [mutateAsync, queryClient, toolId, work],
  );

  return { ids, request };
}
