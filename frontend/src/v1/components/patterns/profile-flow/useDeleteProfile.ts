import { useQueryClient } from "@tanstack/react-query";
import { confirm } from "@v1/components/ui/dialog";
import { toast } from "@v1/lib/notify";
import { useCallback } from "react";
import { isInUse, type ProfileApi } from "./api";
import type { Profile } from "./types";

export type DeleteProfileOptions = Readonly<{
  /**
   * The blocked confirm's link to where the profile is used (P2-T12's Used
   * in). Without it, the blocked confirm shows the reason and Close only.
   */
  usedIn?: (profile: Pick<Profile, "id" | "name">) => void;
}>;

/**
 * Deletes a profile after the destructive confirm (L09). When the server
 * refuses because the profile is in use, the blocked confirm shows its
 * reason. Resolves true once the profile is gone.
 */
export function useDeleteProfile(
  api: ProfileApi,
  { usedIn }: DeleteProfileOptions = {},
): (profile: Pick<Profile, "id" | "name">) => Promise<boolean> {
  const queryClient = useQueryClient();
  return useCallback(
    async (profile) => {
      let refusal: string | null = null;
      const deleted = await confirm({
        tone: "destructive",
        title: `Delete “${profile.name}”?`,
        description: `Workflows and projects that use this ${api.texts.noun} stop working until another is chosen.`,
        consequence: "This cannot be undone.",
        confirmLabel: `Delete ${api.texts.noun}`,
        action: async () => {
          try {
            await api.remove(profile.id);
          } catch (error) {
            if (!isInUse(error)) {
              throw error;
            }
            // Answered as a blocked confirm once this one closes.
            refusal = error.message;
          }
        },
      });
      if (!deleted) {
        return false;
      }
      if (refusal !== null) {
        await confirm({
          tone: "blocked",
          title: `“${profile.name}” is in use`,
          reason: refusal,
          link: usedIn
            ? {
                label: "See where it is used",
                onSelect: () => usedIn(profile),
              }
            : undefined,
        });
        return false;
      }
      // The deleted profile's own settings are not refetched: they are gone,
      // and its open drawer would only fetch a 404.
      const gone = api.settings(profile.id).queryKey;
      await queryClient.invalidateQueries({
        queryKey: api.allKey(),
        predicate: ({ queryKey }) =>
          !gone.every((part, index) => queryKey[index] === part),
      });
      toast.success(`Deleted “${profile.name}”`);
      return true;
    },
    [api, queryClient, usedIn],
  );
}
