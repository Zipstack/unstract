import { ACTION_ICONS } from "@v1/lib/icons";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { type LucideIcon, Search } from "lucide-react";
import type { JSX, ReactNode } from "react";
import { type StateAction, StatePanel } from "./StatePanel";

export type EmptyStateProps = Readonly<{
  icon: LucideIcon;
  title: string;
  description: ReactNode;
  /** The one primary action; omit it when the user may not take it. */
  action?: StateAction;
  /** An optional outline action beside it ("Import Project"). */
  secondaryAction?: StateAction;
}>;

/** Nothing exists yet: the page's words, and the create flow when the user may create. */
export function EmptyState(props: EmptyStateProps): JSX.Element {
  return (
    <StatePanel
      {...props}
      data-slot="empty-state"
      data-testid={STATE_TEST_IDS.empty}
    />
  );
}

export type NoResultsProps = Readonly<{
  title: string;
  description: ReactNode;
  onClear: () => void;
}>;

/** Search or filters left no rows: Clear search puts the whole list back. */
export function NoResults({
  title,
  description,
  onClear,
}: NoResultsProps): JSX.Element {
  return (
    <StatePanel
      icon={Search}
      title={title}
      description={description}
      action={{
        label: "Clear search",
        icon: ACTION_ICONS.close,
        onSelect: onClear,
      }}
      data-slot="no-results"
      data-testid={STATE_TEST_IDS.noResults}
    />
  );
}
