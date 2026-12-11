// SEAM: P2-T05 #2604
// Stands in for `@v1/components/patterns/profile-flow` until #2604 merges:
// the same names and props, so the swap is this file's import changing to
// that module, then deleting this file.

import type { UseQueryOptions } from "@tanstack/react-query";
import {
  Dialog,
  DialogBody,
  DialogCancel,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from "@v1/components/ui/dialog";
import { providerKey } from "@v1/lib/provider";
import { type AdapterType, adapterKeys } from "@v1/services/adapters";
import { listAdapterProviders } from "@v1/services/defaults";
import type { JSX } from "react";

// SEAM: P2-T05 #2604 (types.ts: the adapter half of ProfileTarget, and the Profile fields read here)
export type ProfileTarget = Readonly<{
  kind: "adapter";
  adapterType: AdapterType;
}>;
export type Profile = Readonly<{ id: string; name: string }>;
export type Provider = Readonly<{
  id: string;
  name: string;
  description: string;
  icon: string;
}>;

// SEAM: P2-T05 #2604 (api.ts: profileApi, of which only `providers` is read here)
export type FlowQuery<T> = UseQueryOptions<T, Error, T, readonly unknown[]>;
export type ProfileApi = Readonly<{ providers: () => FlowQuery<Provider[]> }>;

// SEAM: P2-T05 #2604 (api.ts)
export function profileApi(target: ProfileTarget): ProfileApi {
  const { adapterType } = target;
  return {
    providers: () => ({
      queryKey: [...adapterKeys.all(), "providers", adapterType, "visible"],
      queryFn: async ({ queryKey: [org], signal }) =>
        (
          await listAdapterProviders(adapterType, {
            signal,
            org: org as string,
          })
        ).map((p) => ({ ...p, name: normaliseProviderName(p.id, p.name) })),
      staleTime: Number.POSITIVE_INFINITY,
    }),
  };
}

// SEAM: P2-T05 #2604 (ProfileFlowDialog.tsx)
export type ProfileFlowDialogProps = Readonly<{
  target: ProfileTarget;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editId?: string;
  providerId?: string;
  onSaved?: (profile: Profile) => void;
}>;

// SEAM: P2-T05 #2604 (ProfileFlowDialog.tsx): the add flow arrives with it.
export function ProfileFlowDialog({
  target,
  open,
  onOpenChange,
}: ProfileFlowDialogProps): JSX.Element {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="sm" aria-describedby={undefined}>
        <DialogHeader title={`New ${target.adapterType} profile`} />
        <DialogBody>
          <p className="ui:m-0 ui:text-body-small">
            Adding a profile arrives with the profile flows (P2-T05).
          </p>
        </DialogBody>
        <DialogFooter>
          <DialogCancel>Close</DialogCancel>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// SEAM: P2-T05 #2604 (providers.ts): the real one maps code names to curated ones.
export function normaliseProviderName(id: string, name: string): string {
  return name.trim() || providerKey(id);
}
