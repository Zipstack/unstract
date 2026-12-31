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
} from "@v1/services/promptDocuments";
import { useCallback } from "react";
import { useStore } from "zustand";
import { defaultIndexStatus } from "./documentFacts";
import { documentWork } from "./documentWork";

/** How often an index task's status is read. */
export const INDEX_POLL_MS = 5000;
/** A task with no end after this is given up: the backend's own limit for one is an hour. */
export const INDEX_LIMIT_MS = 60 * 60_000;
/** Reads of the list after a task ends: its new state is written just after. */
const RESULT_READS = 3;

export type Indexing = Readonly<{
  /** Ids asked to index in this page load that have not finished. */
  ids: ReadonlySet<string>;
  request: (document: PromptDocument) => void;
}>;

const pause = () =>
  new Promise<void>((resolve) => setTimeout(resolve, INDEX_POLL_MS));

/** The document's state under the default profile, comparable with ===. */
function stateOf(document: PromptDocument | undefined): string {
  const status = document ? defaultIndexStatus(document) : undefined;
  return JSON.stringify([status?.status, status?.failure_reason]);
}

async function taskEnd(
  toolId: string,
  taskId: string,
  org: string,
): Promise<void> {
  const deadline = Date.now() + INDEX_LIMIT_MS;
  while (Date.now() < deadline) {
    await pause();
    try {
      const status = await fetchTaskStatus({ toolId, taskId }, { org });
      if (status !== "processing") {
        return;
      }
    } catch (error) {
      const { kind } = toApiError(error);
      if (kind === "not_found" || kind === "forbidden") {
        return;
      }
      // Anything else says nothing about the task: ask again.
    }
  }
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
  await taskEnd(toolId, await start(), org);
  void queryClient.invalidateQueries({ queryKey: extract });
  // An index that changes nothing the list shows uses all the reads.
  for (let read = 0; read < RESULT_READS; read++) {
    if (read > 0) {
      await pause();
    }
    const rows = await queryClient
      .fetchQuery({ ...list, staleTime: 0 })
      .catch(() => undefined);
    const now = rows?.find((row) => row.document_id === documentId);
    if (rows && stateOf(now) !== stateOf(document)) {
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
    mutationFn: (params: DocumentRef) => indexPromptDocument(params),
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
