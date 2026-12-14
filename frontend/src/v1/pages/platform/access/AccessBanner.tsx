import type { LucideIcon } from "lucide-react";
import { type JSX, type ReactNode, useId } from "react";

export type AccessBannerProps = Readonly<{
  icon: LucideIcon;
  title: string;
  detail: string;
  /** A button at the banner's end. */
  action?: ReactNode;
  "data-testid"?: string;
}>;

/** The summary over a segment (frames P04, P08, P09): a count, what it means, and the one action it suggests. */
export function AccessBanner({
  icon: Icon,
  title,
  detail,
  action,
  "data-testid": testId,
}: AccessBannerProps): JSX.Element {
  const titleId = useId();
  return (
    <section
      aria-labelledby={titleId}
      data-testid={testId}
      className="ui:flex ui:items-center ui:gap-3 ui:rounded-lg ui:border ui:border-border ui:bg-card ui:px-4 ui:py-3"
    >
      <span className="ui:flex ui:size-9 ui:shrink-0 ui:items-center ui:justify-center ui:rounded-md ui:bg-primary-muted">
        <Icon aria-hidden className="ui:size-4 ui:text-primary" />
      </span>
      <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col">
        <h2
          id={titleId}
          className="ui:m-0 ui:text-body ui:font-semibold ui:text-foreground"
        >
          {title}
        </h2>
        <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
          {detail}
        </p>
      </div>
      {action}
    </section>
  );
}
