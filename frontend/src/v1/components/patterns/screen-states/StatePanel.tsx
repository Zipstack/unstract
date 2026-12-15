import { Button } from "@v1/components/ui/button";
import { cn } from "@v1/lib/cn";
import type { LucideIcon } from "lucide-react";
import { type JSX, type ReactNode, useId } from "react";

export type StateAction = Readonly<{
  label: string;
  icon?: LucideIcon;
  onSelect: () => void;
}>;

export type StatePanelProps = Readonly<{
  icon: LucideIcon;
  title: string;
  description: ReactNode;
  /** The one primary action. */
  action?: StateAction;
  /** An outline action drawn before the primary one. */
  secondaryAction?: StateAction;
  /** `h1` only where the panel replaces the whole page, outside the shell's context bar. */
  heading?: "h1" | "h2";
  role?: "alert";
  "data-testid"?: string;
  "data-slot"?: string;
  className?: string;
}>;

/*
 * The one pattern every full-area state shares (frame 621:231): 56 badge in
 * primary-muted with a 24 primary glyph, spacer 24, title, spacer 10, body up
 * to 480 wide, spacer 26, then the actions at 36. Not exported from the kit:
 * a page asks for a named state, so the pattern cannot drift per page.
 */
export function StatePanel({
  icon: Icon,
  title,
  description,
  action,
  secondaryAction,
  heading: Heading = "h2",
  role,
  "data-testid": testId,
  "data-slot": slot = "state-panel",
  className,
}: StatePanelProps): JSX.Element {
  const titleId = useId();
  return (
    <section
      role={role}
      aria-labelledby={titleId}
      data-slot={slot}
      data-testid={testId}
      className={cn(
        "ui:flex ui:flex-1 ui:flex-col ui:items-center ui:justify-center ui:px-6 ui:py-16 ui:text-center",
        className,
      )}
    >
      <span className="ui:flex ui:size-14 ui:items-center ui:justify-center ui:rounded-xl ui:bg-primary-muted">
        <Icon aria-hidden className="ui:size-6 ui:text-primary" />
      </span>
      <Heading
        id={titleId}
        className="ui:mt-6 ui:mb-0 ui:text-section-title ui:font-semibold ui:text-foreground"
      >
        {title}
      </Heading>
      <p className="ui:mt-2.5 ui:mb-0 ui:max-w-120 ui:text-body ui:text-muted-foreground">
        {description}
      </p>
      {action || secondaryAction ? (
        <div className="ui:mt-6.5 ui:flex ui:flex-wrap ui:justify-center ui:gap-2">
          {secondaryAction ? (
            <Button
              variant="outline"
              size="lg"
              leadingIcon={secondaryAction.icon}
              onClick={() => secondaryAction.onSelect()}
            >
              {secondaryAction.label}
            </Button>
          ) : null}
          {action ? (
            <Button
              size="lg"
              leadingIcon={action.icon}
              onClick={() => action.onSelect()}
            >
              {action.label}
            </Button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
