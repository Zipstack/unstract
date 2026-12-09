// SEAM: replace with P2-T01's ContextBar from `@v1/shell` (#2554, UN-4274).
// Same props (title, subtitle, actions); the real one portals into the shell's
// context bar, and renders in place outside a shell, as this one does.

import type { JSX, ReactNode } from "react";

export type ContextBarProps = Readonly<{
  title: string;
  subtitle?: ReactNode;
  /** Secondary then primary actions, right-aligned. */
  actions?: ReactNode;
}>;

/** The page's h1 and its primary action. */
export function ContextBar({
  title,
  subtitle,
  actions,
}: ContextBarProps): JSX.Element {
  return (
    <div
      data-slot="context-bar"
      className="ui:flex ui:h-13 ui:min-w-0 ui:shrink-0 ui:items-center ui:gap-2.5 ui:border-b ui:border-border ui:px-4"
    >
      <h1 className="ui:m-0 ui:min-w-0 ui:truncate ui:text-body ui:font-semibold ui:text-foreground">
        {title}
      </h1>
      {subtitle && (
        <div className="ui:flex ui:shrink-0 ui:items-center ui:gap-2.5 ui:text-muted-foreground">
          {subtitle}
        </div>
      )}
      {actions && (
        <div className="ui:ml-auto ui:flex ui:shrink-0 ui:items-center ui:gap-2">
          {actions}
        </div>
      )}
    </div>
  );
}
