import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "@v1/lib/notify";
import type { CapabilityKey } from "@v1/lib/permissions";
import {
  type CapabilityDetail,
  type CapabilitySetting,
  capabilityKeys,
  updateCapabilities,
} from "@v1/services/capabilities";
import { useRef } from "react";
import { savedMessage } from "./copy";

export type CapabilityChange = Readonly<{
  key: CapabilityKey;
  setting: CapabilitySetting;
  /** The row's title, for the confirmation. */
  title: string;
}>;

/**
 * Saves one capability at once and confirms it. The row shows the new
 * setting while it saves. The saves go out one at a time, in the order they
 * were made, so the server ends on the last choice; when the last change to a
 * row fails, the row goes back to what the server last confirmed, and
 * app/query.ts reports the error.
 */
export function useSaveCapability() {
  const queryClient = useQueryClient();
  // Per row: the id of its latest change, how many are unsettled, and the
  // setting the server last confirmed.
  const latest = useRef(new Map<CapabilityKey, number>());
  const pending = useRef(new Map<CapabilityKey, number>());
  const confirmed = useRef(new Map<CapabilityKey, CapabilitySetting>());
  const setRow = (key: CapabilityKey, next: Partial<CapabilityDetail>) =>
    queryClient.setQueryData<readonly CapabilityDetail[]>(
      capabilityKeys.all(),
      (rows) =>
        rows?.map((row) => (row.key === key ? { ...row, ...next } : row)),
    );
  const isLatest = (key: CapabilityKey, id: number) =>
    latest.current.get(key) === id;

  return useMutation({
    scope: { id: "organization-capabilities" },
    mutationFn: ({ key, setting }: CapabilityChange) =>
      updateCapabilities({ [key]: setting }),
    onMutate: async ({ key, setting }) => {
      await queryClient.cancelQueries({ queryKey: capabilityKeys.all() });
      if (!pending.current.get(key)) {
        const shown = queryClient
          .getQueryData<readonly CapabilityDetail[]>(capabilityKeys.all())
          ?.find((row) => row.key === key)?.setting;
        if (shown) {
          confirmed.current.set(key, shown);
        }
      }
      pending.current.set(key, (pending.current.get(key) ?? 0) + 1);
      const id = (latest.current.get(key) ?? 0) + 1;
      latest.current.set(key, id);
      setRow(key, { setting });
      return { id };
    },
    onSuccess: (rows, { key, setting, title }, context) => {
      const saved = rows.find((row) => row.key === key);
      if (saved) {
        confirmed.current.set(key, saved.setting);
        if (isLatest(key, context.id)) {
          setRow(key, saved);
        }
      }
      toast.success(savedMessage(title, setting));
    },
    onError: (_error, { key }, context) => {
      const previous = confirmed.current.get(key);
      if (context && previous && isLatest(key, context.id)) {
        setRow(key, { setting: previous });
      }
    },
    onSettled: (_data, _error, { key }) => {
      pending.current.set(key, (pending.current.get(key) ?? 1) - 1);
    },
  });
}
