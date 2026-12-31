import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "@v1/lib/notify";
import {
  type PromptDocument,
  promptDocumentKeys,
  type UploadedDocument,
  type UploadParams,
  uploadPromptDocument,
} from "@v1/services/promptDocuments";
import { reportApiError } from "@v1/services/report";
import { useCallback, useEffect, useRef } from "react";
import { useStore } from "zustand";
import { documentWork, type UploadRow } from "./documentWork";
import { planUploads, type UploadPolicy } from "./uploadPolicy";

let nextKey = 0;

export type UseUploadsOptions = Readonly<{
  toolId: string;
  policy: UploadPolicy;
  /** Names already in the list; a file with one of them is refused. */
  existingNames: readonly string[];
  onUploaded?: (document: UploadedDocument) => void;
}>;

export type Uploads = Readonly<{
  rows: readonly UploadRow[];
  add: (files: readonly File[]) => void;
}>;

/**
 * Uploads files one at a time, so each row shows its own progress. Refused
 * files never start: each gets a toast saying why. A failed upload is
 * reported by the app's mutation handler (a toast with the request id) and its
 * row goes; the next file still uploads. The queue belongs to the tool, not the
 * panel: it goes on when the panel closes, and is shown when it opens again.
 */
export function useUploads({
  toolId,
  policy,
  existingNames,
  onUploaded,
}: UseUploadsOptions): Uploads {
  const queryClient = useQueryClient();
  const work = documentWork(queryClient, toolId);
  const rows = useStore(work, (state) => state.uploads);
  useEffect(() => {
    if (work.getState().unlisted.some((name) => existingNames.includes(name))) {
      work.setState(({ unlisted }) => ({
        unlisted: unlisted.filter((name) => !existingNames.includes(name)),
      }));
    }
  }, [existingNames, work]);
  // The queue drains after an unmount (each file belongs to its tool), but a
  // panel that has gone is not told: its callbacks belong to another screen.
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const { mutateAsync } = useMutation({
    mutationFn: (params: UploadParams) => uploadPromptDocument(params),
  });

  const pump = useCallback(async () => {
    const patch = (key: string, change: Partial<UploadRow>) =>
      work.setState(({ uploads }) => ({
        uploads: uploads.map((row) =>
          row.key === key ? { ...row, ...change } : row,
        ),
      }));
    // The list this tool's uploads land in, read while the page is still on it.
    const listKey = promptDocumentKeys.list(toolId);
    // One file at a time, whichever panel added it: a started one goes on alone.
    while (!work.getState().uploads.some((row) => row.started)) {
      const [row] = work.getState().uploads;
      if (!row) {
        return;
      }
      const { key, file } = row;
      patch(key, { started: true });
      let document: UploadedDocument | null = null;
      try {
        document = await mutateAsync({
          toolId,
          file,
          onProgress: (loaded) => patch(key, { loaded }),
        });
      } catch {
        // Already shown: the mutation cache reports every failed mutation.
      }
      // Read the list either way: a failed answer can follow a stored file.
      await queryClient.invalidateQueries({ queryKey: listKey });
      const listed = queryClient
        .getQueryData<PromptDocument[]>(listKey)
        ?.some(({ document_name }) => document_name === file.name);
      work.setState(({ uploads, unlisted }) => ({
        uploads: uploads.filter((candidate) => candidate.key !== key),
        unlisted: document && !listed ? [...unlisted, file.name] : unlisted,
      }));
      if (document) {
        row.onStored(document);
      }
    }
  }, [mutateAsync, queryClient, toolId, work]);

  const onStored = useCallback(
    (document: UploadedDocument) => {
      if (!mounted.current) {
        return;
      }
      try {
        onUploaded?.(document);
      } catch (error) {
        // The workspace's callback failing must not strand the queue.
        reportApiError(error);
      }
    },
    [onUploaded],
  );

  const add = useCallback(
    (files: readonly File[]) => {
      const { uploads, unlisted } = work.getState();
      const plan = planUploads(files, policy, [
        ...existingNames,
        ...unlisted,
        ...uploads.map((row) => row.file.name),
      ]);
      for (const { name, reason } of plan.refused) {
        toast.error(`${name} was not uploaded`, { description: reason });
      }
      const added = plan.accepted.map((file) => ({
        key: `upload-${nextKey++}`,
        file,
        loaded: 0,
        started: false,
        onStored,
      }));
      if (added.length === 0) {
        return;
      }
      work.setState((state) => ({ uploads: [...state.uploads, ...added] }));
      void pump();
    },
    [existingNames, onStored, policy, pump, work],
  );

  return { rows, add };
}
