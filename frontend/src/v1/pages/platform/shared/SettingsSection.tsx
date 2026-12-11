import { Card } from "@v1/components/ui/display";
import { type JSX, type ReactNode, useId } from "react";

export type SettingsSectionProps = Readonly<{
  title: string;
  description: string;
  /** The fields. */
  children: ReactNode;
  /** Beside the fields, at the end: a save bar or an action. */
  aside?: ReactNode;
  "data-testid"?: string;
}>;

/** A General card (frame P02): its name and purpose on the left, the fields on the right. */
export function SettingsSection({
  title,
  description,
  children,
  aside,
  "data-testid": testId,
}: SettingsSectionProps): JSX.Element {
  const titleId = useId();
  return (
    <Card role="group" aria-labelledby={titleId} data-testid={testId}>
      <div className="ui:grid ui:grid-cols-3 ui:gap-6 ui:p-6">
        <div className="ui:flex ui:flex-col ui:gap-1">
          <h2
            id={titleId}
            className="ui:m-0 ui:text-section-title ui:font-semibold ui:text-foreground"
          >
            {title}
          </h2>
          <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
            {description}
          </p>
        </div>
        <div className="ui:col-span-2 ui:flex ui:items-start ui:gap-6">
          <div className="ui:min-w-0 ui:flex-1">{children}</div>
          {aside ? (
            <div className="ui:flex ui:shrink-0 ui:items-center ui:gap-3 ui:self-center">
              {aside}
            </div>
          ) : null}
        </div>
      </div>
    </Card>
  );
}
