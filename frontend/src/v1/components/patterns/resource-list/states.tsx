// SEAM: replace with P1-T14 screen-state kit (UN-4376): its EmptyState and
// NoResults. Keep the props; the list passes the page's copy and one action.

import { Button } from "@v1/components/ui/button";
import { ACTION_ICONS } from "@v1/lib/icons";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import type { LucideIcon } from "lucide-react";
import { Search } from "lucide-react";
import type { JSX, ReactNode } from "react";

export type StateAction = Readonly<{
  label: string;
  icon?: LucideIcon;
  onSelect: () => void;
}>;

type StateProps = Readonly<{
  icon: LucideIcon;
  title: string;
  description: ReactNode;
  action?: StateAction;
  "data-testid"?: string;
}>;

/* The one pattern the dev spec fixes (section 8): 56 badge, title, body up to 480 wide, one primary action. */
function StatePanel({
  icon: Icon,
  title,
  description,
  action,
  "data-testid": testId,
}: StateProps): JSX.Element {
  return (
    <div
      data-testid={testId}
      className="ui:flex ui:flex-col ui:items-center ui:justify-center ui:gap-3 ui:px-6 ui:py-16 ui:text-center"
    >
      <span className="ui:flex ui:size-14 ui:items-center ui:justify-center ui:rounded-lg ui:bg-primary-muted">
        <Icon aria-hidden className="ui:size-6 ui:text-primary" />
      </span>
      <h2 className="ui:m-0 ui:text-section-title ui:font-semibold ui:text-foreground">
        {title}
      </h2>
      <p className="ui:m-0 ui:max-w-120 ui:text-body-small ui:text-muted-foreground">
        {description}
      </p>
      {action && (
        <Button
          className="ui:mt-2"
          leadingIcon={action.icon}
          onClick={action.onSelect}
        >
          {action.label}
        </Button>
      )}
    </div>
  );
}

/** Nothing exists yet: the page's words, and the create flow when the user may create. */
export function EmptyState(
  props: Omit<StateProps, "data-testid">,
): JSX.Element {
  return <StatePanel {...props} data-testid={STATE_TEST_IDS.empty} />;
}

/** Search or filters left no rows: Clear search puts the whole list back. */
export function NoResults({
  title,
  description,
  onClear,
}: Readonly<{
  title: string;
  description: ReactNode;
  onClear: () => void;
}>): JSX.Element {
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
      data-testid="v1-state-no-results"
    />
  );
}
