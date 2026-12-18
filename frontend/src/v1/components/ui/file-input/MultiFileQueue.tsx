import { cn } from "@v1/lib/cn";
import type { JSX } from "react";
import { FileRow } from "./FileRow";
import { type FileQueueItem, queueSummary } from "./files";
import { UploadProgressRow } from "./UploadProgressRow";

type Named =
  | Readonly<{ "aria-label": string; "aria-labelledby"?: never }>
  | Readonly<{ "aria-labelledby": string; "aria-label"?: never }>;

export type MultiFileQueueProps = Named &
  Readonly<{
    items: readonly FileQueueItem[];
    /** Called with the id of one failed file; the other rows are untouched. */
    onRetry?: (id: string) => void;
    /** Called with the id of a file to remove, or of an upload to cancel. */
    onRemove?: (id: string) => void;
    className?: string;
    /** On the list; each row gets `<id>-item-<item id>`. */
    "data-testid"?: string;
  }>;

/**
 * The files of one upload batch, one row each. Controlled: it draws `items`
 * and reports Retry and Remove by id, and the consumer changes only that
 * item, so a failed file retries alone while the rest of the queue runs on.
 * A polite live summary announces status changes.
 */
export function MultiFileQueue({
  items,
  onRetry,
  onRemove,
  className,
  "data-testid": testId,
  ...named
}: MultiFileQueueProps): JSX.Element {
  return (
    <div
      data-slot="file-queue"
      className={cn("ui:flex ui:flex-col", className)}
    >
      <ul
        {...named}
        data-testid={testId}
        className="ui:m-0 ui:flex ui:list-none ui:flex-col ui:gap-2 ui:p-0"
      >
        {items.map((item) => (
          <li
            key={item.id}
            data-testid={testId ? `${testId}-item-${item.id}` : undefined}
          >
            {item.status === "uploading" ? (
              <UploadProgressRow
                name={item.name}
                size={item.size}
                type={item.type}
                progress={item.progress}
                onCancel={onRemove ? () => onRemove(item.id) : undefined}
              />
            ) : (
              <FileRow
                name={item.name}
                size={item.size}
                type={item.type}
                status={item.status}
                error={item.error}
                onRetry={onRetry ? () => onRetry(item.id) : undefined}
                onRemove={onRemove ? () => onRemove(item.id) : undefined}
              />
            )}
          </li>
        ))}
      </ul>
      <output aria-live="polite" className="ui:sr-only">
        {queueSummary(items)}
      </output>
    </div>
  );
}
