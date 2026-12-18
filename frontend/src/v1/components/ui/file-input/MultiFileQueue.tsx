import { cn } from "@v1/lib/cn";
import { type JSX, useLayoutEffect, useRef } from "react";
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

/** The row whose Retry, Remove or Cancel was used, and what had focus then. */
type Refocus = Readonly<{ id: string; index: number; from: Element | null }>;

/**
 * Where focus goes once the used button is gone: the same row's first
 * button, else the first button in a later row, else the list itself.
 */
function refocusTarget(
  list: HTMLUListElement,
  items: readonly FileQueueItem[],
  target: Refocus,
): HTMLElement {
  const rows = Array.from(list.children);
  const at = items.findIndex((item) => item.id === target.id);
  const own = at >= 0 ? rows[at]?.querySelector("button") : null;
  // A removed row's successor now sits at its old index.
  const later = rows
    .slice(at >= 0 ? at + 1 : target.index)
    .map((row) => row.querySelector("button"))
    .find((button) => button !== null);
  return own ?? later ?? list;
}

/**
 * The files of one upload batch, one row each. Controlled: it draws `items`
 * and reports Retry and Remove by id, and the consumer changes only that
 * item, so a failed file retries alone while the rest of the queue runs on.
 * A polite live summary announces status changes. When Retry, Remove or
 * Cancel takes its own button away (the row changes status or leaves),
 * focus moves to the nearest remaining button rather than the page.
 */
export function MultiFileQueue({
  items,
  onRetry,
  onRemove,
  className,
  "data-testid": testId,
  ...named
}: MultiFileQueueProps): JSX.Element {
  const listRef = useRef<HTMLUListElement | null>(null);
  const refocus = useRef<Refocus | null>(null);

  useLayoutEffect(() => {
    const target = refocus.current;
    const list = listRef.current;
    if (target === null || list === null) {
      return;
    }
    const active = document.activeElement;
    // The used button is still there: the consumer has not changed the row yet.
    if (active === target.from && list.contains(active)) {
      return;
    }
    refocus.current = null;
    // Focus left the button on purpose; only a lost focus is put back.
    if (active === null || active === document.body) {
      refocusTarget(list, items, target).focus();
    }
  });

  const act =
    (handler: (id: string) => void, id: string, index: number) => () => {
      refocus.current = { id, index, from: document.activeElement };
      handler(id);
    };

  return (
    <div
      data-slot="file-queue"
      className={cn("ui:flex ui:flex-col", className)}
    >
      <ul
        {...named}
        ref={listRef}
        // Focus lands here when the last button in the queue goes away.
        tabIndex={-1}
        data-testid={testId}
        className="ui:m-0 ui:flex ui:list-none ui:flex-col ui:gap-2 ui:rounded-md ui:p-0 ui:outline-none ui:focus-visible:focus-ring"
      >
        {items.map((item, index) => (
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
                onCancel={onRemove ? act(onRemove, item.id, index) : undefined}
              />
            ) : (
              <FileRow
                name={item.name}
                size={item.size}
                type={item.type}
                status={item.status}
                error={item.error}
                onRetry={onRetry ? act(onRetry, item.id, index) : undefined}
                onRemove={onRemove ? act(onRemove, item.id, index) : undefined}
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
