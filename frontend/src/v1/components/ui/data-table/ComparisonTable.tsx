import { ScrollArea } from "@v1/components/ui/display";
import { cn } from "@v1/lib/cn";
import type { JSX, ReactNode } from "react";

export type ComparisonColumn = Readonly<{ id: string; header: ReactNode }>;

export type ComparisonRow = Readonly<{
  label: string;
  /** Sets the row's cells in semibold, for the row a reader compares first. */
  emphasis?: boolean;
  /** Keyed by column id. */
  cells: Readonly<Record<string, ReactNode>>;
}>;

export type ComparisonTableProps = Readonly<{
  /** The table's accessible name, read from a hidden caption. */
  caption: string;
  /** Names the scroll region; it must not repeat the caption. */
  scrollLabel: string;
  /** The header over the row labels. */
  cornerLabel: string;
  columns: readonly ComparisonColumn[];
  rows: readonly ComparisonRow[];
}>;

// The first column stays in view while the columns scroll sideways.
const STICKY = "ui:sticky ui:left-0 ui:z-10 ui:bg-card";
const CELL = "ui:py-3 ui:pr-4 ui:align-top ui:text-body-small";

/**
 * Items side by side, one per column, with a row header per feature: the
 * transpose of a DataTable, which holds one record per row. Static content,
 * so it has no sorting or selection. It scrolls sideways on a narrow page.
 */
export function ComparisonTable({
  caption,
  scrollLabel,
  cornerLabel,
  columns,
  rows,
}: ComparisonTableProps): JSX.Element {
  return (
    <div className="ui:overflow-hidden ui:rounded-xl ui:border ui:border-border ui:bg-card ui:text-card-foreground">
      <ScrollArea label={scrollLabel} orientation="horizontal">
        {/* Fixed layout: the label column takes 24 %, the rest split evenly. */}
        <table className="ui:w-full ui:min-w-200 ui:table-fixed ui:border-collapse">
          <caption className="ui:sr-only">{caption}</caption>
          <colgroup>
            <col className="ui:w-6/25" />
          </colgroup>
          <thead>
            <tr className="ui:border-b ui:border-border">
              <th
                scope="col"
                className={cn(
                  STICKY,
                  "ui:px-6 ui:py-3.5 ui:text-left ui:align-top ui:text-overline ui:text-muted-foreground",
                )}
              >
                {cornerLabel}
              </th>
              {columns.map((column) => (
                <th
                  key={column.id}
                  scope="col"
                  className="ui:py-3.5 ui:pr-4 ui:text-left ui:align-top ui:text-body-small ui:font-semibold"
                >
                  {column.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr
                key={row.label}
                className="ui:border-b ui:border-border ui:last:border-b-0"
              >
                <th
                  scope="row"
                  className={cn(
                    STICKY,
                    "ui:px-6 ui:py-3 ui:text-left ui:align-top ui:text-body-small ui:font-medium",
                  )}
                >
                  {row.label}
                </th>
                {columns.map((column) => (
                  <td
                    key={column.id}
                    className={cn(CELL, row.emphasis && "ui:font-semibold")}
                  >
                    {row.cells[column.id]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollArea>
    </div>
  );
}
