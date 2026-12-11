import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@v1/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogCancel,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from "@v1/components/ui/dialog";
import { InlineAlert } from "@v1/components/ui/feedback";
import { SearchField } from "@v1/components/ui/form";
import { Radio, RadioGroup } from "@v1/components/ui/toggles";
import { toast } from "@v1/lib/notify";
import { canCreate } from "@v1/lib/permissions";
import { capabilityQueries } from "@v1/services/capabilities";
import {
  type DefaultCandidate,
  type DefaultSlot,
  defaultKeys,
  SLOT_ADAPTER_TYPE,
  setDefaultProfile,
} from "@v1/services/defaults";
import { toApiError } from "@v1/services/errors";
import { type JSX, useState } from "react";
import { ProfileFlowDialog } from "./profileFlowSeam";
import {
  type ProviderNames,
  profileFacts,
  SLOT_COPY,
  usageText,
} from "./slots";

/** Lists longer than this get a search box. */
const SEARCH_FROM = 8;

export type DefaultPickerProps = Readonly<{
  slot: DefaultSlot;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The profile in the slot now, if any. */
  currentId: string | null;
  candidates: readonly DefaultCandidate[];
  providerName: ProviderNames;
}>;

function describe(
  profile: DefaultCandidate,
  current: boolean,
  providerName: ProviderNames,
): string {
  return [
    profileFacts(profile, providerName),
    current ? "current default" : usageText(profile.used_in_count),
  ]
    .filter(Boolean)
    .join(" · ");
}

/** Change a default (frame P28): the profiles of its type, the current one marked, and what changing it does. */
export function DefaultPicker({
  slot,
  open,
  onOpenChange,
  currentId,
  candidates,
  providerName,
}: DefaultPickerProps): JSX.Element {
  const copy = SLOT_COPY[slot];
  const queryClient = useQueryClient();
  const [picked, setPicked] = useState<string | null>(currentId);
  const [search, setSearch] = useState("");
  const [adding, setAdding] = useState(false);
  const capabilities = useQuery(capabilityQueries.list());
  const canAdd = canCreate(
    capabilities.data,
    slot === "llm" ? "create_llm_adapters" : "create_other_adapters",
  );
  const save = useMutation({
    mutationFn: (id: string) => setDefaultProfile(slot, id),
    meta: { notify: false },
    onSuccess: async (_, id) => {
      const name = candidates.find((c) => c.id === id)?.adapter_name ?? "";
      await queryClient.invalidateQueries({ queryKey: defaultKeys.profiles() });
      toast.success(`Default ${copy.noun} set to ${name}`);
      onOpenChange(false);
    },
  });

  const needle = search.trim().toLowerCase();
  const shown = candidates.filter(
    (c) =>
      needle === "" ||
      c.adapter_name.toLowerCase().includes(needle) ||
      profileFacts(c, providerName).toLowerCase().includes(needle),
  );
  const error = save.error ? toApiError(save.error) : null;

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange} busy={save.isPending}>
        <DialogContent size="md" data-testid="platform-default-picker">
          <DialogHeader
            title={`Change the default ${copy.noun}`}
            description={copy.impact}
          />
          <DialogBody>
            <div className="ui:flex ui:flex-col ui:gap-3">
              {candidates.length > SEARCH_FROM ? (
                <SearchField
                  aria-label={`Search ${copy.noun} profiles`}
                  value={search}
                  onValueChange={setSearch}
                />
              ) : null}
              {candidates.length === 0 ? (
                <div
                  className="ui:flex ui:flex-col ui:items-start ui:gap-2"
                  data-testid="platform-default-picker-empty"
                >
                  <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
                    You have no {copy.noun} profiles yet.
                  </p>
                  {canAdd ? (
                    <Button variant="outline" onClick={() => setAdding(true)}>
                      New {copy.noun} profile
                    </Button>
                  ) : null}
                </div>
              ) : (
                <RadioGroup
                  label="Pick a profile"
                  value={picked ?? ""}
                  onValueChange={setPicked}
                >
                  {shown.map((c) => (
                    <Radio
                      key={c.id}
                      value={c.id}
                      disabled={c.is_deprecated}
                      label={
                        c.is_deprecated
                          ? `${c.adapter_name} (deprecated)`
                          : c.adapter_name
                      }
                      description={describe(
                        c,
                        c.id === currentId,
                        providerName,
                      )}
                      className="ui:rounded-md ui:border ui:border-border ui:px-3 ui:py-2"
                    />
                  ))}
                  {shown.length === 0 ? (
                    <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
                      No profile matches “{search.trim()}”.
                    </p>
                  ) : null}
                </RadioGroup>
              )}
              {error ? (
                <InlineAlert title={error.message}>
                  {error.requestId ? `Request ID ${error.requestId}` : null}
                </InlineAlert>
              ) : null}
            </div>
          </DialogBody>
          <DialogFooter>
            <DialogCancel />
            <Button
              size="lg"
              loading={save.isPending}
              disabled={!save.isPending && (!picked || picked === currentId)}
              onClick={() => picked && save.mutate(picked)}
            >
              Set as default
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <ProfileFlowDialog
        target={{ kind: "adapter", adapterType: SLOT_ADAPTER_TYPE[slot] }}
        open={adding}
        onOpenChange={setAdding}
        onSaved={(profile) => setPicked(profile.id)}
      />
    </>
  );
}
