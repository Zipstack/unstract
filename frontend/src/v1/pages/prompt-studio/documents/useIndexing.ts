import {
  type QueryClient,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { notify } from "@v1/lib/notify";
import { currentOrganizationId } from "@v1/services/context";
import { toApiError } from "@v1/services/errors";
import {
  type DocumentRef,
  fetchTaskStatus,
  indexPromptDocument,
  type PromptDocument,
  promptDocumentKeys,
  promptDocumentQueries,
} from "@v1/services/promptDocuments";
import { useCallback } from "react";
import { useStore } from "zustand";
import { defaultIndexStatus } from "./documentFacts";
import { documentWork } from "./documentWork";

export const INDEX_POLL_MS = 5000;
/** A task with no end after this is given up: the backend's own limit for one is an hour. */
export const INDEX_LIMIT_MS = 60 * 60_000;
const READ_TIMEOUT_MS = 30_000;
/**
 * Reads of the list after a task ends, over two minutes. A separate job writes
 * the document's new state, a failed one too: the task's own status does not
 * tell them apart.
 */
const RESULT_READS = 24;
/** Reads before the row settles when the result may look like the old state. */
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

/** Whether the task ended; false when that cannot be learnt. */
async function taskEnded(
  toolId: string,
  taskId: string,
  org: string,
): Promise<boolean> {
  const deadline = Date.now() + INDEX_LIMIT_MS;
  while (Date.now() < deadline) {
    await pause();
    try {
      const status = await fetchTaskStatus(
        { toolId, taskId },
        { org, signal: AbortSignal.timeout(READ_TIMEOUT_MS) },
      );
      if (status !== "processing") {
        return true;
      }
    } catch (error) {
      const { kind } = toApiError(error);
      if (kind === "not_found" || kind === "forbidden") {
        break;
      }
      // Anything else says nothing about the task: ask again.
    }
  }
  return false;
}

/** Reads the list until `document`'s state differs, or `reads` run out. */
async function stateChanged(
  queryClient: QueryClient,
  toolId: string,
  document: PromptDocument,
  reads: number,
): Promise<boolean> {
  const list = promptDocumentQueries.list(toolId);
  for (let read = 0; read < reads; read++) {
    if (read > 0) {
      await pause();
    }
    const rows = await Promise.race([
      queryClient.fetchQuery({ ...list, staleTime: 0 }).catch(() => undefined),
      pause(READ_TIMEOUT_MS),
    ]);
    const now = rows?.find((row) => row.document_id === document.document_id);
    if (rows && stateOf(now) !== stateOf(document)) {
      return true;
    }
  }
  return false;
}

/**
 * Follows an index task to its end, then refreshes what it may have changed.
 * Resolves when the row may settle; a late result is still picked up after.
 */
async function followIndexing(
  queryClient: QueryClient,
  toolId: string,
  document: PromptDocument,
  start: () => Promise<string>,
): Promise<void> {
  // Read now: the user may have left the page by the time the task ends.
  const org = currentOrganizationId();
  const extract = promptDocumentKeys.content({
    toolId,
    documentId: document.document_id,
    view: "EXTRACT",
  });
  const ended = await taskEnded(toolId, await start(), org);
  void queryClient.invalidateQueries({ queryKey: extract });
  const status = defaultIndexStatus(document)?.status;
  // Any result changes a document that has none, so its row waits for it.
  if (ended && status !== "indexed" && status !== "failed") {
    if (!(await stateChanged(queryClient, toolId, document, RESULT_READS))) {
      notify({
        kind: "warning",
        title: `No index result for ${document.document_name} yet`,
        description: "Reload the page to check again.",
      });
    }
    return;
  }
  if (!(await stateChanged(queryClient, toolId, document, UNCHANGED_READS))) {
    void pause().then(() =>
      stateChanged(
        queryClient,
        toolId,
        document,
        RESULT_READS - UNCHANGED_READS,
      ),
    );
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
