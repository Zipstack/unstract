import { cn } from "@v1/lib/cn";
import { ChevronLeft, ChevronRight } from "lucide-react";
import {
  type JSX,
  type KeyboardEvent,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";

export const DEFAULT_PAGE_SIZES: readonly number[] = [10, 20, 50, 100];

export type PaginationProps = Readonly<{
  /** The current page, from 1. */
  page: number;
  pageSize: number;
  /** Entries across all pages; 0 while the count is not known yet. */
  total: number;
  /**
   * Called with the page to show. Besides user input, it fires once when
   * `page` is past the end of a non-empty list, with the last page.
   */
  onPageChange: (page: number) => void;
  /** Shows the page-size select when given. */
  onPageSizeChange?: (pageSize: number) => void;
  pageSizeOptions?: readonly number[];
  /** Names the landmark; default "Pagination". */
  "aria-label"?: string;
  /** Lands on the landmark; its controls are found by role inside it. */
  "data-testid"?: string;
  className?: string;
}>;

/** Pages needed for `total` entries; at least 1, so an empty list is page 1 of 1. */
export function pageCount(total: number, pageSize: number): number {
  if (!(pageSize > 0) || !(total > 0)) {
    return 1;
  }
  return Math.ceil(total / pageSize);
}

/** "Showing 1 to 10 of 42 entries", the table-footer copy of frame 756:982. */
export function rangeText(
  page: number,
  pageSize: number,
  total: number,
): string {
  if (!(total > 0)) {
    return "No entries";
  }
  if (!(pageSize > 0)) {
    return `${total} ${total === 1 ? "entry" : "entries"}`;
  }
  const first = Math.min((page - 1) * pageSize + 1, total);
  const last = Math.min(page * pageSize, total);
  return `Showing ${first} to ${last} of ${total} ${total === 1 ? "entry" : "entries"}`;
}

const CONTROL =
  "ui:box-border ui:inline-flex ui:h-8 ui:items-center ui:justify-center ui:gap-1 ui:rounded-md ui:border ui:border-solid ui:border-border ui:bg-card ui:font-sans ui:text-body-small ui:font-medium ui:text-foreground ui:outline-none ui:focus-visible:focus-ring";

const BUTTON = cn(
  CONTROL,
  "ui:cursor-pointer ui:px-3 ui:not-aria-disabled:hover:bg-accent ui:aria-disabled:cursor-not-allowed ui:aria-disabled:text-muted-foreground ui:aria-disabled:opacity-60",
);

/**
 * Range text, page size, Previous and Next, and a page box that jumps on
 * Enter (Escape or leaving the box puts the current page back). Previous is
 * disabled on the first page and Next on the last; they stay focusable
 * (`aria-disabled`), so focus does not drop to the page when one reaches an
 * end.
 */
export function Pagination({
  page,
  pageSize,
  total,
  onPageChange,
  onPageSizeChange,
  pageSizeOptions = DEFAULT_PAGE_SIZES,
  "aria-label": label = "Pagination",
  "data-testid": testId,
  className,
}: PaginationProps): JSX.Element {
  const pages = pageCount(total, pageSize);
  const current = Math.min(Math.max(1, Math.trunc(page) || 1), pages);
  // What the user is typing, and the page it was typed on: a page change from
  // outside (a new search, a smaller total) drops an uncommitted entry.
  const [draft, setDraft] = useState<{ text: string; on: number } | null>(null);
  const typed = draft?.on === current ? draft.text : null;
  // Drop it for good once the page moves, so it cannot come back if the page
  // returns to where it was typed.
  useEffect(() => {
    if (draft !== null && draft.on !== current) {
      setDraft(null);
    }
  }, [draft, current]);
  const sizeId = useId();

  // A page past the end of a non-empty list (the total shrank, or the page
  // size grew) is shown as the last page; tell the parent once, so the rows it
  // loads match the footer. A total of 0 is skipped: it is also what a list
  // shows before its count arrives, and resetting then would lose a page
  // restored from the URL.
  const onPageChangeRef = useRef(onPageChange);
  useEffect(() => {
    onPageChangeRef.current = onPageChange;
  }, [onPageChange]);
  useEffect(() => {
    if (total > 0 && current !== page) {
      onPageChangeRef.current(current);
    }
  }, [current, page, total]);

  const atFirst = current <= 1;
  const atLast = current >= pages;

  const go = (target: number): void => {
    const next = Math.min(Math.max(1, target), pages);
    if (next !== page) {
      onPageChange(next);
    }
  };

  // Keep the first row on screen in view when the page size changes.
  const changeSize = (size: number): void => {
    onPageSizeChange?.(size);
    if (size > 0) {
      const first = (current - 1) * pageSize;
      const next = Math.floor(first / size) + 1;
      if (next !== page) {
        onPageChange(next);
      }
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>): void => {
    if (event.key === "Enter") {
      event.preventDefault();
      const target = Number.parseInt(typed ?? "", 10);
      setDraft(null);
      if (Number.isFinite(target)) {
        go(target);
      }
    } else if (event.key === "Escape") {
      setDraft(null);
    }
  };

  return (
    <nav
      data-slot="pagination"
      data-testid={testId}
      aria-label={label}
      className={cn(
        "ui:flex ui:flex-wrap ui:items-center ui:gap-2 ui:text-body-small ui:text-muted-foreground",
        className,
      )}
    >
      <p className="ui:m-0" aria-live="polite">
        {rangeText(current, pageSize, total)}
      </p>
      <span className="ui:flex-1" />
      {onPageSizeChange && (
        <span className="ui:inline-flex ui:items-center ui:gap-2">
          <label htmlFor={sizeId}>Rows per page</label>
          <select
            id={sizeId}
            value={pageSize}
            onChange={(event) => changeSize(Number(event.target.value))}
            className={cn(CONTROL, "ui:cursor-pointer ui:px-2")}
          >
            {(pageSizeOptions.includes(pageSize)
              ? pageSizeOptions
              : [...pageSizeOptions, pageSize].sort((a, b) => a - b)
            ).map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </select>
        </span>
      )}
      <span className="ui:inline-flex ui:items-center ui:gap-2">
        <button
          type="button"
          className={BUTTON}
          aria-disabled={atFirst}
          onClick={() => {
            if (!atFirst) {
              go(current - 1);
            }
          }}
        >
          <ChevronLeft aria-hidden className="ui:size-3.5" />
          Previous
        </button>
        <span className="ui:inline-flex ui:items-center ui:gap-2">
          <span aria-hidden>Page</span>
          <input
            type="text"
            inputMode="numeric"
            aria-label={`Page number, 1 to ${pages}`}
            value={typed ?? String(current)}
            onChange={(event) =>
              setDraft({ text: event.target.value, on: current })
            }
            onKeyDown={onKeyDown}
            onBlur={() => setDraft(null)}
            disabled={pages <= 1}
            className={cn(
              CONTROL,
              "ui:w-12 ui:px-2 ui:text-center ui:disabled:text-muted-foreground",
            )}
          />
          <span aria-hidden>{`of ${pages}`}</span>
        </span>
        <button
          type="button"
          className={BUTTON}
          aria-disabled={atLast}
          onClick={() => {
            if (!atLast) {
              go(current + 1);
            }
          }}
        >
          Next
          <ChevronRight aria-hidden className="ui:size-3.5" />
        </button>
      </span>
    </nav>
  );
}
