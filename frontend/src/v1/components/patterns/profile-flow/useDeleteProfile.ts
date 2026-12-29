import { useQueryClient } from "@tanstack/react-query";
import type { ResourceDelete } from "@v1/components/patterns/resource-list";
import { useMemo } from "react";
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
 * Delete for the resource list (L09): the confirm's text, the call, and the
 * server's reason when it refuses because the profile is in use (409).
 */
export function useDeleteProfile(
  api: ProfileApi,
  { usedIn }: DeleteProfileOptions = {},
): ResourceDelete<Profile> {
  const queryClient = useQueryClient();
  return useMemo(
    () => ({
      confirm: () => ({
        description: `Workflows and projects that use this ${api.texts.noun} stop working until another is chosen.`,
      }),
      run: async (profile) => {
        await api.remove(profile.id);
        // Skip the deleted profile's own settings; an open drawer would fetch a 404.
        const gone = api.settings(profile.id).queryKey;
        await queryClient.invalidateQueries({
          queryKey: api.allKey(),
          predicate: ({ queryKey }) =>
            !gone.every((part, index) => queryKey[index] === part),
        });
      },
      refusal: (error) => (isInUse(error) ? error.message : null),
      blockedLink: usedIn
        ? (profile) => ({
            label: "See where it is used",
            onSelect: () => usedIn(profile),
          })
        : undefined,
    }),
    [api, queryClient, usedIn],
  );
}
