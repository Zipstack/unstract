import { useQueries, useQuery } from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import { Card } from "@v1/components/ui/display";
import { InlineAlert, SkeletonText } from "@v1/components/ui/feedback";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import {
  DEFAULT_SLOTS,
  type DefaultCandidate,
  type DefaultProfiles,
  type DefaultSlot,
  defaultQueries,
  SLOT_ADAPTER_TYPE,
} from "@v1/services/defaults";
import { toApiError } from "@v1/services/errors";
import { type JSX, useState } from "react";
import { DefaultPicker } from "./DefaultPicker";
import { DefaultRow, type SlotState, slotState } from "./DefaultRow";
import { profileApi } from "./profileFlowSeam";
import { providerNames, SLOT_COPY } from "./slots";

/** Platform → Defaults (frames P26 to P29): the user's four default profiles. */
export function DefaultsTab(): JSX.Element {
  const profiles = useQuery(defaultQueries.profiles());
  return (
    <div
      className="ui:flex ui:flex-col ui:gap-4"
      data-testid="platform-defaults"
    >
      <QueryView query={profiles}>
        {(current) => <Slots current={current} />}
      </QueryView>
    </div>
  );
}

function Slots({
  current,
}: Readonly<{ current: DefaultProfiles }>): JSX.Element {
  // `seq` gives each opening a fresh picker; it stays mounted while it closes, so focus returns to Change.
  const [picker, setPicker] = useState<{
    slot: DefaultSlot;
    open: boolean;
    seq: number;
  } | null>(null);
  const openPicker = (slot: DefaultSlot) =>
    setPicker((p) => ({ slot, open: true, seq: (p?.seq ?? 0) + 1 }));
  const candidates = useQueries({
    queries: DEFAULT_SLOTS.map((slot) =>
      defaultQueries.candidates(SLOT_ADAPTER_TYPE[slot]),
    ),
  });
  const providers = useQueries({
    queries: DEFAULT_SLOTS.map((slot) =>
      profileApi({
        kind: "adapter",
        adapterType: SLOT_ADAPTER_TYPE[slot],
      }).providers(),
    ),
  });
  const names = providerNames(providers.flatMap((p) => p.data ?? []));

  const failed = candidates.find((q) => q.isError && q.dataUpdatedAt === 0);
  if (failed) {
    const error = toApiError(failed.error);
    return (
      <InlineAlert
        title={error.message}
        onRetry={() => {
          for (const q of candidates.filter((c) => c.isError)) {
            void q.refetch();
          }
        }}
        data-testid={STATE_TEST_IDS.error}
      >
        {error.requestId ? `Request ID ${error.requestId}` : null}
      </InlineAlert>
    );
  }
  if (candidates.some((q) => q.data === undefined)) {
    return <SkeletonText lines={8} data-testid={STATE_TEST_IDS.loading} />;
  }
  const lists = Object.fromEntries(
    DEFAULT_SLOTS.map((slot, i) => [slot, candidates[i].data ?? []]),
  ) as Record<DefaultSlot, DefaultCandidate[]>;
  const states = Object.fromEntries(
    DEFAULT_SLOTS.map((slot) => [slot, slotState(current[slot], lists[slot])]),
  ) as Record<DefaultSlot, SlotState>;
  const missing = DEFAULT_SLOTS.filter((s) => states[s].kind === "missing");
  const noneSet = DEFAULT_SLOTS.every((s) => states[s].kind === "unset");

  return (
    <>
      {noneSet ? (
        <InlineAlert
          kind="warning"
          title="None of the four defaults is set"
          data-testid={STATE_TEST_IDS.empty}
        >
          Everyone building a prompt, workflow or index has to pick all four by
          hand, every time — and nothing stops two people picking differently.
        </InlineAlert>
      ) : null}
      {missing.map((slot) => (
        <InlineAlert
          key={slot}
          title={`The default ${SLOT_COPY[slot].noun} no longer exists`}
          data-testid={`platform-default-missing-${slot}`}
        >
          It was deleted, or is no longer shared with you. Pick a new one so new
          work does not start without it.
        </InlineAlert>
      ))}
      <Card className="ui:divide-y ui:divide-border">
        {DEFAULT_SLOTS.map((slot) => (
          <DefaultRow
            key={slot}
            slot={slot}
            state={states[slot]}
            providerName={names}
            onChange={openPicker}
          />
        ))}
      </Card>
      {picker ? (
        <DefaultPicker
          key={picker.seq}
          slot={picker.slot}
          open={picker.open}
          onOpenChange={(open) => setPicker({ ...picker, open })}
          currentId={
            states[picker.slot].kind === "set" ? current[picker.slot] : null
          }
          candidates={lists[picker.slot]}
          providerName={names}
        />
      ) : null}
    </>
  );
}
