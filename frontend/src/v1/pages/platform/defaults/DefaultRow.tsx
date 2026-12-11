import { ProviderLogo } from "@v1/components/ui/BrandMark";
import { Button } from "@v1/components/ui/button";
import { cn } from "@v1/lib/cn";
import type { DefaultCandidate, DefaultSlot } from "@v1/services/defaults";
import type { JSX } from "react";
import {
  type ProviderNames,
  profileFacts,
  SLOT_COPY,
  usageText,
} from "./slots";

/** What a slot holds: nothing, a profile the user can use, or an id that is no longer among them. */
export type SlotState =
  | Readonly<{ kind: "unset" }>
  | Readonly<{ kind: "set"; profile: DefaultCandidate }>
  | Readonly<{ kind: "missing" }>;

export function slotState(
  id: string | null,
  candidates: readonly DefaultCandidate[],
): SlotState {
  if (id === null) {
    return { kind: "unset" };
  }
  const profile = candidates.find((c) => c.id === id);
  return profile ? { kind: "set", profile } : { kind: "missing" };
}

export type DefaultRowProps = Readonly<{
  slot: DefaultSlot;
  state: SlotState;
  providerName: ProviderNames;
  onChange: (slot: DefaultSlot) => void;
}>;

const BOX = "ui:flex ui:min-w-0 ui:items-center ui:gap-3 ui:rounded-md";

/** One default (frames P26, P27, P29): what it decides, what holds it now, and Change. */
export function DefaultRow({
  slot,
  state,
  providerName,
  onChange,
}: DefaultRowProps): JSX.Element {
  const copy = SLOT_COPY[slot];
  const Icon = copy.icon;
  const titleId = `platform-default-${slot}`;
  // A retired provider still runs, but new work should move off it.
  const deprecated =
    state.kind === "set" && state.profile.is_deprecated === true;
  return (
    // biome-ignore lint/a11y/useSemanticElements: a group of a heading and its controls, not a fieldset of inputs.
    <div
      role="group"
      aria-labelledby={titleId}
      data-testid={`platform-default-${slot}`}
      data-state={deprecated ? "deprecated" : state.kind}
      className={cn(
        "ui:grid ui:grid-cols-12 ui:items-center ui:gap-4 ui:px-6 ui:py-4",
        state.kind === "missing" && "ui:bg-destructive/5",
      )}
    >
      <div className="ui:col-span-5 ui:flex ui:items-start ui:gap-3">
        <span className="ui:flex ui:size-10 ui:shrink-0 ui:items-center ui:justify-center ui:rounded-md ui:bg-primary-muted">
          <Icon aria-hidden className="ui:size-5 ui:text-primary" />
        </span>
        <div className="ui:flex ui:min-w-0 ui:flex-col">
          <h2
            id={titleId}
            className="ui:m-0 ui:text-body ui:font-semibold ui:text-foreground"
          >
            {copy.title}
          </h2>
          <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
            {copy.description}
          </p>
        </div>
      </div>
      <div className="ui:col-span-4">
        <Holder state={state} slot={slot} providerName={providerName} />
      </div>
      <div className="ui:col-span-3 ui:flex ui:items-center ui:justify-end ui:gap-4">
        <span className="ui:text-body-small ui:text-muted-foreground">
          {state.kind === "set"
            ? usageText(state.profile.used_in_count)
            : state.kind === "unset"
              ? "—"
              : null}
        </span>
        <Button
          variant={
            state.kind === "set" && !deprecated
              ? "outline"
              : state.kind === "missing"
                ? "destructive"
                : "primary"
          }
          size="lg"
          aria-describedby={titleId}
          onClick={() => onChange(slot)}
        >
          {state.kind === "set" && !deprecated
            ? "Change"
            : state.kind !== "unset"
              ? "Pick a new one"
              : "Choose"}
        </Button>
      </div>
    </div>
  );
}

function Holder({
  state,
  slot,
  providerName,
}: Readonly<{
  state: SlotState;
  slot: DefaultSlot;
  providerName: ProviderNames;
}>): JSX.Element {
  if (state.kind === "unset") {
    return (
      <span className="ui:inline-flex ui:rounded-md ui:border ui:border-dashed ui:border-border ui:px-3 ui:py-2 ui:text-body-small ui:text-muted-foreground">
        Not set
      </span>
    );
  }
  if (state.kind === "missing") {
    return (
      <div
        className={cn(
          BOX,
          "ui:border ui:border-destructive ui:bg-card ui:px-3 ui:py-2",
        )}
      >
        <div className="ui:flex ui:min-w-0 ui:flex-col">
          <span className="ui:text-body-small ui:font-medium ui:text-destructive">
            No longer available
          </span>
          <span className="ui:text-caption ui:text-muted-foreground">
            Deleted, or no longer shared with you
          </span>
        </div>
      </div>
    );
  }
  const { profile } = state;
  return (
    <div className={cn(BOX, "ui:bg-muted ui:px-3 ui:py-2")}>
      <ProviderLogo
        provider={profile.adapter_id}
        name={providerName(profile.adapter_id)}
        icon={profile.icon}
        category={SLOT_COPY[slot].category}
        decorative
      />
      <div className="ui:flex ui:min-w-0 ui:flex-col">
        <span className="ui:truncate ui:text-body-small ui:font-medium ui:text-foreground">
          {profile.adapter_name}
        </span>
        <span className="ui:truncate ui:text-caption ui:text-muted-foreground">
          {profileFacts(profile, providerName)}
        </span>
        {profile.is_deprecated ? (
          <span className="ui:text-caption ui:font-medium ui:text-warning">
            Deprecated: its provider is retired
          </span>
        ) : null}
      </div>
    </div>
  );
}
