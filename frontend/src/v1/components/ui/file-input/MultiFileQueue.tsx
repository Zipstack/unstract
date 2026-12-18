import { cn } from "@v1/lib/cn";
import {
  type JSX,
  type MouseEvent,
  useEffect,
  useLayoutEffect,
  useRef,
} from "react";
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

/** The row whose Retry, Remove or Cancel was used, and that button. */
type Refocus = Readonly<{ id: string; index: number; button: Element }>;

const firstButton = (row: Element) => row.querySelector("button");

const DIALOG = '[role="dialog"], [role="alertdialog"]';

/**
 * Where focus goes once the used button is gone: the same row's first
 * button, else the first button in a later row, else in the nearest earlier
 * row, else the list itself.
 */
function refocusTarget(
  list: HTMLUListElement,
  items: readonly FileQueueItem[],
  target: Refocus,
): HTMLElement {
  const rows = Array.from(list.children);
  const at = items.findIndex((item) => item.id === target.id);
  // A removed row's successor now sits at its old index.
  const split = at >= 0 ? at : target.index;
  const own = at >= 0 ? firstButton(rows[at]) : null;
  const later = rows
    .slice(at >= 0 ? at + 1 : split)
    .map(firstButton)
    .find((button) => button !== null);
  const earlier = rows
    .slice(0, split)
    .reverse()
    .map(firstButton)
    .find((button) => button !== null);
  return own ?? later ?? earlier ?? list;
}

/**
 * The files of one upload batch, one row each. Controlled: it draws `items`
 * and reports Retry and Remove by id, and the consumer changes only that
 * item, so a failed file retries alone while the rest of the queue runs on.
 * A polite live summary announces status changes. When Retry, Remove or
 * Cancel takes its own button away (the row changes status or leaves) and
 * focus went with it to the page, focus moves to the row's first remaining
 * button, else a later row's, else an earlier row's, else the list.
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
  // The button a click inside the list landed on, read by the row's handler.
  const clicked = useRef<Element | null>(null);

  useLayoutEffect(() => {
    const target = refocus.current;
    const list = listRef.current;
    if (target === null || list === null) {
      return;
    }
    // The used button is still on the page: the consumer has not changed the
    // row yet, or is asking first.
    if (target.button.isConnected) {
      return;
    }
    refocus.current = null;
    // Only focus that went to the page with the button is put back; focus
    // anywhere else was moved there and stays.
    const active = document.activeElement;
    if (active === null || active === document.body) {
      refocusTarget(list, items, target).focus();
    }
  });

  // A pointer press outside the list means the user went elsewhere: a later
  // change to the row must not pull focus back. A press in a dialog answers
  // what the action asked, such as a confirm, so it keeps the button.
  useEffect(() => {
    const forget = (event: PointerEvent) => {
      const at = event.target instanceof Element ? event.target : null;
      if (at?.closest(DIALOG) || listRef.current?.contains(at)) {
        return;
      }
      refocus.current = null;
    };
    document.addEventListener("pointerdown", forget, true);
    return () => document.removeEventListener("pointerdown", forget, true);
  }, []);

  // Read from the click, not from focus: Safari and touch do not focus a
  // clicked button.
  const onClickCapture = (event: MouseEvent<HTMLUListElement>) => {
    clicked.current =
      event.target instanceof Element ? event.target.closest("button") : null;
  };

  const act =
    (handler: (id: string) => void, id: string, index: number) => () => {
      const button = clicked.current;
      clicked.current = null;
      refocus.current = button ? { id, index, button } : null;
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
        onClickCapture={onClickCapture}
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
