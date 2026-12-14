import { cn } from "@v1/lib/cn";
import { Fragment, type JSX, type ReactNode } from "react";

export type KeyValueItem = Readonly<{ label: string; value: ReactNode }>;

export type KeyValueListProps = Readonly<{
  /** Labels must be unique within the list; they are the React keys. */
  items: ReadonlyArray<KeyValueItem>;
  className?: string;
}>;

/** Label and value pairs in two columns; a long value wraps in its column. */
export function KeyValueList({
  items,
  className,
}: KeyValueListProps): JSX.Element {
  return (
    <dl
      data-slot="key-value-list"
      className={cn(
        "ui:m-0 ui:grid ui:grid-cols-[auto_minmax(0,1fr)] ui:gap-x-3.5 ui:gap-y-1.5 ui:text-body-small",
        className,
      )}
    >
      {items.map(({ label, value }) => (
        <Fragment key={label}>
          <dt className="ui:text-muted-foreground">{label}</dt>
          <dd className="ui:m-0 ui:min-w-0 ui:wrap-anywhere">{value}</dd>
        </Fragment>
      ))}
    </dl>
  );
}
