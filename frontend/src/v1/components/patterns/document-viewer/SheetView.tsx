import { useVirtualizer } from "@tanstack/react-virtual";
import { Button } from "@v1/components/ui/button";
import { InlineAlert } from "@v1/components/ui/feedback";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@v1/components/ui/navigation";
import { cn } from "@v1/lib/cn";
import { mergeRefs } from "@v1/lib/merge-refs";
import {
  DEFAULT_COLUMN_PX,
  DEFAULT_ROW_PX,
  MAX_LOAD_ALL_ROWS,
} from "@v1/lib/spreadsheet/limits";
import type {
  BlockRequest,
  CellRange,
  SheetMeta,
  SpreadsheetFailure,
} from "@v1/lib/spreadsheet/types";
import {
  type KeyboardEvent,
  type MouseEvent,
  type Ref,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import type { PdfPageListHandle } from "./PdfPageList";

export interface SheetViewProps {
  sheets: readonly SheetMeta[];
  /** The display text of a block of cells, from the spreadsheet's worker. */
  readBlock: (request: BlockRequest) => Promise<string[][]>;
  /**
   * Reads a cut-short sheet again, up to the "Load all" limit. Resolves with
   * why it failed, or null.
   */
  onLoadAll: (sheet: number) => Promise<SpreadsheetFailure | null>;
  /**
   * Sheets the viewer could not load in full again after it restarted, and
   * why; a "Load all" from this view takes precedence.
   */
  loadFailures?: ReadonlyMap<number, SpreadsheetFailure["kind"]>;
  /** Sheets the workbook has past those it keeps. */
  omittedSheets?: number;
  onKeyDown?: (event: KeyboardEvent<HTMLElement>) => void;
  ref?: Ref<PdfPageListHandle>;
}

export { DEFAULT_COLUMN_PX, DEFAULT_ROW_PX };
const HEADER_PX = 24;
/** Cells fetched from the worker at a time, and blocks kept per sheet. */
export const BLOCK_ROWS = 100;
export const BLOCK_COLUMNS = 50;
const MAX_CACHED_BLOCKS = 200;
/**
 * Characters of cell text kept per sheet in blocks out of view. The blocks
 * in view are kept whatever their size: the cells in view and at most
 * MAX_MERGE_BLOCKS for merges, each at most MAX_BLOCK_TEXT characters, so
 * 16 merge blocks add at most 4,000,000.
 */
export const MAX_CACHED_CHARS = 20_000_000;
/**
 * Most merges drawn at once, and most blocks read for their text. A merge
 * reaching a sheet's far corner is in view from anywhere below and right of
 * it, so a file can put every merge in view together.
 */
export const MAX_MERGES_SHOWN = 500;
export const MAX_MERGE_BLOCKS = 16;

/** Excel's name for a 0-based column: A, …, Z, AA, … */
export function columnName(index: number): string {
  let name = "";
  for (let n = index + 1; n > 0; n = Math.floor((n - 1) / 26)) {
    name = String.fromCharCode(65 + ((n - 1) % 26)) + name;
  }
  return name;
}

/** Classes that read the geometry a `style` sets as custom properties (rule S1). */
const X = "ui:left-(--x)";
const Y = "ui:top-(--y)";
const W = "ui:w-(--w)";
const H = "ui:h-(--h)";
const LH = "ui:leading-(--lh)";

/** Where each row or column starts, and where the last one ends. */
function offsets(
  count: number,
  sizes: Readonly<Record<number, number>>,
  fallback: number,
): Float64Array {
  const out = new Float64Array(count + 1);
  for (let i = 0; i < count; i += 1) {
    out[i + 1] = out[i] + (sizes[i] ?? fallback);
  }
  return out;
}

/** The sheet the viewer opens on: the first one Excel would show. */
function firstShown(sheets: readonly SheetMeta[]): number {
  const index = sheets.findIndex((sheet) => !sheet.hidden);
  return index === -1 ? 0 : index;
}

const panel =
  "ui:flex ui:h-full ui:min-h-48 ui:flex-col ui:items-center ui:justify-center ui:gap-1 ui:p-6 ui:text-center ui:text-body ui:text-muted-foreground";

const SHEET_MESSAGES: Record<SheetMeta["kind"], readonly [string, string]> = {
  chart: ["This sheet is a chart", "Charts can't be previewed."],
  unreadable: [
    "This sheet couldn't be read",
    "The file names it, but it holds nothing the viewer can read.",
  ],
  grid: ["This sheet is empty", "There are no cells to show."],
};

function SheetMessage({ sheet }: { sheet: SheetMeta }) {
  const [title, detail] = SHEET_MESSAGES[sheet.kind];
  return (
    <div className={panel}>
      <p className="ui:m-0 ui:text-section-title ui:text-foreground">{title}</p>
      <p className="ui:m-0">{detail}</p>
    </div>
  );
}

function noticeTitle(sheet: SheetMeta): string {
  if (!sheet.truncated) {
    return `Showing the first ${sheet.columnCount.toLocaleString()} columns`;
  }
  if (sheet.rowCount === 0) {
    // The cells start past the rows read, or the file overstates its size.
    return "No cells in the rows read so far";
  }
  const shown = sheet.rowCount.toLocaleString();
  return sheet.totalRows === null
    ? `Showing the first ${shown} rows`
    : `Showing the first ${shown} of ${sheet.totalRows.toLocaleString()} rows`;
}

function loadAllFailureText(kind: SpreadsheetFailure["kind"]): string {
  if (kind === "timeout") {
    return "Loading all rows took too long.";
  }
  return kind === "stopped"
    ? "The viewer restarted before all rows loaded."
    : "The rest of this sheet couldn't be read.";
}

const NO_FAILURES: ReadonlyMap<number, SpreadsheetFailure["kind"]> = new Map();

function TruncationNotice({
  sheet,
  failure,
  loading,
  onLoadAll,
  ref,
}: {
  sheet: SheetMeta;
  failure: SpreadsheetFailure["kind"] | undefined;
  loading: boolean;
  onLoadAll: (button: HTMLElement) => void;
  ref: Ref<HTMLDivElement>;
}) {
  const canLoadAll = sheet.loadable;
  // Nothing is wrong with a sheet whose load the viewer's restart cut off.
  const showButton = canLoadAll && (!failure || failure === "stopped");
  const loadAll = (event: MouseEvent<HTMLElement>) => {
    if (!loading) {
      onLoadAll(event.currentTarget);
    }
  };
  let detail = "Large sheets open cut short so the preview stays fast.";
  if (sheet.sizeLimited) {
    detail = "The rest of this sheet is too large to preview.";
  } else if (!canLoadAll) {
    const limit = MAX_LOAD_ALL_ROWS.toLocaleString();
    detail =
      sheet.totalRows === null
        ? `This sheet may have rows past row ${limit}, which can't be previewed.`
        : `Sheets longer than ${limit} rows can't be previewed in full.`;
  } else if (failure) {
    detail = loadAllFailureText(failure);
  } else if (sheet.totalRows === null) {
    detail = "The sheet may have more rows than were read.";
  }
  return (
    <InlineAlert
      ref={ref}
      tabIndex={-1}
      kind="info"
      className="ui:m-2"
      title={noticeTitle(sheet)}
    >
      <div className="ui:flex ui:flex-wrap ui:items-center ui:gap-2">
        <span>{detail}</span>
        {showButton && (
          <Button
            size="xs"
            variant="outline"
            loading={loading}
            onClick={loadAll}
          >
            Load all rows
          </Button>
        )}
      </div>
    </InlineAlert>
  );
}

/** One block of cells, or a request for it still on its way. */
type Block = string[][] | "pending";

interface SheetGridProps {
  sheet: SheetMeta;
  index: number;
  readBlock: SheetViewProps["readBlock"];
  scrollRef: Ref<HTMLElement>;
}

/**
 * The cells of one sheet. Rows and columns are both virtualised, so only the
 * cells in view are in the DOM, and their text is fetched from the worker a
 * block at a time. The row and column headers sit outside the scrolling body
 * and follow it, so they stay in view on both axes.
 */

interface Line {
  index: number;
  start: number;
  size: number;
}

function lineOf(item: { index: number; start: number; size: number }): Line {
  return { index: item.index, start: item.start, size: item.size };
}

function lineAt(starts: ArrayLike<number>, index: number): Line {
  return {
    index,
    start: starts[index],
    size: starts[index + 1] - starts[index],
  };
}

/** The block holding a cell's text. */
function blockOf(row: number, column: number): string {
  return `${Math.floor(row / BLOCK_ROWS)}:${Math.floor(column / BLOCK_COLUMNS)}`;
}

/**
 * The merges in view to draw: those whose first cell is nearest the view,
 * within MAX_MERGES_SHOWN and MAX_MERGE_BLOCKS.
 */
function nearestMerges(
  inView: readonly CellRange[],
  firstRow: number,
  firstColumn: number,
): readonly CellRange[] {
  if (inView.length <= MAX_MERGES_SHOWN) {
    const blocks = new Set(inView.map((m) => blockOf(m.top, m.left)));
    if (blocks.size <= MAX_MERGE_BLOCKS) {
      return inView;
    }
  }
  const distance = (merge: CellRange) =>
    Math.max(0, firstRow - merge.top) + Math.max(0, firstColumn - merge.left);
  const shown: CellRange[] = [];
  const blocks = new Set<string>();
  for (const merge of [...inView].sort((a, b) => distance(a) - distance(b))) {
    const block = blockOf(merge.top, merge.left);
    if (!blocks.has(block)) {
      if (blocks.size === MAX_MERGE_BLOCKS) {
        continue;
      }
      blocks.add(block);
    }
    shown.push(merge);
    if (shown.length === MAX_MERGES_SHOWN) {
      break;
    }
  }
  return shown;
}

function SheetGrid({ sheet, index, readBlock, scrollRef }: SheetGridProps) {
  const bodyRef = useRef<HTMLElement | null>(null);
  const columnHeaderRef = useRef<HTMLDivElement | null>(null);
  const rowHeaderRef = useRef<HTMLDivElement | null>(null);
  const blocksRef = useRef(new Map<string, Block>());
  const charsRef = useRef(new Map<string, number>());
  const [, setVersion] = useState(0);
  // A block that arrives after the grid is gone has nothing to redraw. One
  // that arrives after a scroll still does, so this is not tied to the
  // visible range.
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const { rowCount, columnCount, rowHeights, columnWidths, merges } = sheet;
  const cachedForRef = useRef(rowCount);
  // The blocks the cells in view need, which the budget never drops.
  const wantedRef = useRef<ReadonlySet<string>>(new Set());
  const rowStarts = useMemo(
    () => offsets(rowCount, rowHeights, DEFAULT_ROW_PX),
    [rowCount, rowHeights],
  );
  const columnStarts = useMemo(
    () => offsets(columnCount, columnWidths, DEFAULT_COLUMN_PX),
    [columnCount, columnWidths],
  );
  // Wide enough for the longest row number.
  const rowHeaderPx = 16 + 8 * String(rowCount).length;

  const rows = useVirtualizer({
    count: rowCount,
    getScrollElement: () => bodyRef.current,
    estimateSize: (i) => rowHeights[i] ?? DEFAULT_ROW_PX,
    overscan: 10,
  });
  const columns = useVirtualizer({
    horizontal: true,
    count: columnCount,
    getScrollElement: () => bodyRef.current,
    estimateSize: (i) => columnWidths[i] ?? DEFAULT_COLUMN_PX,
    overscan: 3,
  });
  const visibleRows = rows.getVirtualItems();
  const visibleColumns = columns.getVirtualItems();
  const firstRow = visibleRows[0]?.index ?? 0;
  const lastRow = visibleRows.at(-1)?.index ?? -1;
  const firstColumn = visibleColumns[0]?.index ?? 0;
  const lastColumn = visibleColumns.at(-1)?.index ?? -1;

  const visibleMerges = useMemo(
    () =>
      nearestMerges(
        merges.filter(
          (merge: CellRange) =>
            merge.bottom >= firstRow &&
            merge.top <= lastRow &&
            merge.right >= firstColumn &&
            merge.left <= lastColumn,
        ),
        firstRow,
        firstColumn,
      ),
    [merges, firstRow, lastRow, firstColumn, lastColumn],
  );

  // The table's rows and cells, in order: those in view, plus the first cell
  // of each merge in view, which holds its text. The merged box is hidden
  // from assistive technology, so that cell must be in the table even when
  // its row or column has scrolled out of the rendered range.
  const tableRows: { row: Line; cells: Line[] }[] = [];
  {
    const viewColumns = visibleColumns.map(lineOf);
    const byRow = new Map<number, { row: Line; cells: Line[] }>();
    for (const row of visibleRows) {
      byRow.set(row.index, { row: lineOf(row), cells: [...viewColumns] });
    }
    for (const merge of visibleMerges) {
      let entry = byRow.get(merge.top);
      if (entry === undefined) {
        entry = { row: lineAt(rowStarts, merge.top), cells: [] };
        byRow.set(merge.top, entry);
      }
      if (!entry.cells.some((column) => column.index === merge.left)) {
        entry.cells.push(lineAt(columnStarts, merge.left));
      }
    }
    for (const index of [...byRow.keys()].sort((x, y) => x - y)) {
      const entry = byRow.get(index) as { row: Line; cells: Line[] };
      entry.cells.sort((x, y) => x.index - y.index);
      tableRows.push(entry);
    }
  }

  // Fetch the blocks the visible cells fall in that are not cached yet, and
  // those holding the text of visible merges, which is in their top-left cell.
  useEffect(() => {
    // "Load all" changes only the row count. The grid stays, and with it the
    // scroll position, but its blocks are read again into an empty cache.
    if (cachedForRef.current !== rowCount) {
      cachedForRef.current = rowCount;
      blocksRef.current = new Map();
      charsRef.current = new Map();
    }
    if (lastRow < firstRow || lastColumn < firstColumn) {
      return;
    }
    const wanted = new Set<string>();
    for (
      let br = Math.floor(firstRow / BLOCK_ROWS);
      br <= Math.floor(lastRow / BLOCK_ROWS);
      br += 1
    ) {
      for (
        let bc = Math.floor(firstColumn / BLOCK_COLUMNS);
        bc <= Math.floor(lastColumn / BLOCK_COLUMNS);
        bc += 1
      ) {
        wanted.add(`${br}:${bc}`);
      }
    }
    for (const merge of visibleMerges) {
      wanted.add(blockOf(merge.top, merge.left));
    }
    wantedRef.current = wanted;
    const blocks = blocksRef.current;
    const chars = charsRef.current;
    // The least recently used block no cell in view needs.
    const evictable = (arrived: string): string | undefined => {
      for (const candidate of blocks.keys()) {
        if (candidate !== arrived && !wantedRef.current.has(candidate)) {
          return candidate;
        }
      }
      return undefined;
    };
    for (const key of wanted) {
      const cached = blocks.get(key);
      if (cached !== undefined) {
        // Most recently used last, so the oldest is evicted first.
        blocks.delete(key);
        blocks.set(key, cached);
        continue;
      }
      const [br, bc] = key.split(":").map(Number);
      blocks.set(key, "pending");
      readBlock({
        sheet: index,
        rowStart: br * BLOCK_ROWS,
        rowEnd: (br + 1) * BLOCK_ROWS,
        columnStart: bc * BLOCK_COLUMNS,
        columnEnd: (bc + 1) * BLOCK_COLUMNS,
      }).then(
        (cells) => {
          let size = 0;
          for (const row of cells) {
            for (const text of row) {
              size += text.length;
            }
          }
          blocks.set(key, cells);
          chars.set(key, size);
          // Counted afresh: replies from earlier scrolls land in between.
          let cachedChars = 0;
          for (const count of chars.values()) {
            cachedChars += count;
          }
          // The cells in view may alone pass the budget; they are kept.
          while (
            blocks.size > MAX_CACHED_BLOCKS ||
            (cachedChars > MAX_CACHED_CHARS && blocks.size > 1)
          ) {
            const oldest = evictable(key);
            if (oldest === undefined) {
              break;
            }
            blocks.delete(oldest);
            cachedChars -= chars.get(oldest) ?? 0;
            chars.delete(oldest);
          }
          if (mountedRef.current) {
            setVersion((version) => version + 1);
          }
        },
        () => blocks.delete(key),
      );
    }
  }, [
    index,
    readBlock,
    rowCount,
    firstRow,
    lastRow,
    firstColumn,
    lastColumn,
    visibleMerges,
  ]);

  const textAt = (row: number, column: number): string => {
    const block = blocksRef.current.get(blockOf(row, column));
    return block === undefined || block === "pending"
      ? ""
      : (block[row % BLOCK_ROWS]?.[column % BLOCK_COLUMNS] ?? "");
  };

  const onScroll = useCallback(() => {
    const body = bodyRef.current;
    if (!body) {
      return;
    }
    if (columnHeaderRef.current) {
      columnHeaderRef.current.style.transform = `translateX(${-body.scrollLeft}px)`;
    }
    if (rowHeaderRef.current) {
      rowHeaderRef.current.style.transform = `translateY(${-body.scrollTop}px)`;
    }
  }, []);

  const header =
    "ui:absolute ui:box-border ui:flex ui:items-center ui:justify-center ui:border-r ui:border-b ui:border-border ui:bg-muted ui:text-caption ui:text-muted-foreground";
  const cell =
    "ui:absolute ui:box-border ui:overflow-hidden ui:border-r ui:border-b ui:border-border ui:px-1.5 ui:text-ellipsis ui:whitespace-nowrap";

  return (
    <div className="ui:relative ui:min-h-0 ui:flex-1 ui:overflow-hidden ui:bg-card ui:text-body-small ui:text-card-foreground">
      <div
        aria-hidden="true"
        className={cn(header, "ui:top-0 ui:left-0 ui:z-30", W, H)}
        style={{ "--w": `${rowHeaderPx}px`, "--h": `${HEADER_PX}px` }}
      />
      <div
        aria-hidden="true"
        className={cn(
          "ui:absolute ui:top-0 ui:right-0 ui:z-20 ui:overflow-hidden",
          X,
          H,
        )}
        style={{ "--x": `${rowHeaderPx}px`, "--h": `${HEADER_PX}px` }}
      >
        <div ref={columnHeaderRef} className="ui:relative ui:h-full">
          {visibleColumns.map((column) => (
            <div
              key={column.key}
              className={cn(header, "ui:top-0", X, W, H)}
              style={{
                "--x": `${column.start}px`,
                "--w": `${column.size}px`,
                "--h": `${HEADER_PX}px`,
              }}
            >
              {columnName(column.index)}
            </div>
          ))}
        </div>
      </div>
      <div
        aria-hidden="true"
        className={cn(
          "ui:absolute ui:bottom-0 ui:left-0 ui:z-20 ui:overflow-hidden",
          Y,
          W,
        )}
        style={{ "--y": `${HEADER_PX}px`, "--w": `${rowHeaderPx}px` }}
      >
        <div ref={rowHeaderRef} className="ui:relative ui:w-full">
          {visibleRows.map((row) => (
            <div
              key={row.key}
              className={cn(header, "ui:left-0", Y, W, H)}
              style={{
                "--y": `${row.start}px`,
                "--h": `${row.size}px`,
                "--w": `${rowHeaderPx}px`,
              }}
            >
              {row.index + 1}
            </div>
          ))}
        </div>
      </div>
      <section
        ref={mergeRefs(bodyRef, scrollRef)}
        aria-label={`Sheet ${sheet.name}`}
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable region must be focusable
        tabIndex={0}
        onScroll={onScroll}
        className={cn(
          "ui:absolute ui:right-0 ui:bottom-0 ui:overflow-auto ui:focus-visible:focus-ring",
          X,
          Y,
        )}
        style={{ "--x": `${rowHeaderPx}px`, "--y": `${HEADER_PX}px` }}
      >
        {/* A real table for assistive technology, laid out as blocks so only
            the rows and cells in view need to exist. */}
        <table
          aria-label={sheet.name}
          aria-rowcount={rowCount}
          aria-colcount={columnCount}
          className={cn("ui:relative ui:block ui:border-collapse", W, H)}
          style={{
            "--w": `${columns.getTotalSize()}px`,
            "--h": `${rows.getTotalSize()}px`,
          }}
        >
          <tbody className="ui:block">
            {tableRows.map(({ row, cells }) => (
              <tr
                key={row.index}
                aria-rowindex={row.index + 1}
                className={cn("ui:absolute ui:left-0 ui:block", Y, W, H)}
                style={{
                  "--y": `${row.start}px`,
                  "--h": `${row.size}px`,
                  "--w": `${columns.getTotalSize()}px`,
                }}
              >
                {cells.map((column) => (
                  <td
                    key={column.index}
                    aria-colindex={column.index + 1}
                    className={cn(cell, "ui:top-0 ui:block", X, W, H, LH)}
                    style={{
                      "--x": `${column.start}px`,
                      "--w": `${column.size}px`,
                      "--h": `${row.size}px`,
                      "--lh": `${row.size}px`,
                    }}
                  >
                    {textAt(row.index, column.index)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {/* Merged cells drawn over the cells they span. The first cell
            underneath carries the text for assistive technology. */}
        <div
          aria-hidden="true"
          className="ui:pointer-events-none ui:absolute ui:top-0 ui:left-0"
        >
          {visibleMerges.map((merge) => (
            <div
              key={`${merge.top}:${merge.left}`}
              data-merge=""
              className={cn(
                cell,
                "ui:z-10 ui:bg-card ui:text-center",
                X,
                Y,
                W,
                H,
                LH,
              )}
              style={{
                "--y": `${rowStarts[merge.top]}px`,
                "--x": `${columnStarts[merge.left]}px`,
                "--w": `${columnStarts[merge.right + 1] - columnStarts[merge.left]}px`,
                "--h": `${rowStarts[merge.bottom + 1] - rowStarts[merge.top]}px`,
                "--lh": `${rowStarts[merge.top + 1] - rowStarts[merge.top]}px`,
              }}
            >
              {textAt(merge.top, merge.left)}
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

/**
 * A spreadsheet: one sheet's cells at a time, with a tab per sheet below
 * them, as in Excel. Read-only. While the cells have focus, the arrow keys
 * and PageUp/PageDown scroll; the tabs switch sheets from the keyboard as any
 * tab list does.
 */
export function SheetView({
  sheets,
  readBlock,
  onLoadAll,
  loadFailures: restartFailures = NO_FAILURES,
  omittedSheets = 0,
  onKeyDown,
  ref,
}: SheetViewProps) {
  const [active, setActive] = useState(() => firstShown(sheets));
  // Why "Load all" failed, by sheet; that sheet keeps the rows it has.
  const [loadFailures, setLoadFailures] = useState<
    ReadonlyMap<number, SpreadsheetFailure["kind"]>
  >(() => new Map());
  // Sheets whose "Load all" is still running, kept here so a sheet switch
  // does not forget one and send it twice.
  const [loadingSheets, setLoadingSheets] = useState<ReadonlySet<number>>(
    () => new Set(),
  );
  // Where focus goes once a "Load all" started from its button settles.
  const [focusAfterLoad, setFocusAfterLoad] = useState<{
    sheet: number;
    target: "grid" | "notice";
  } | null>(null);
  const scrollRef = useRef<HTMLElement | null>(null);
  const noticeRef = useRef<HTMLDivElement | null>(null);
  const activeRef = useRef(active);
  activeRef.current = active;
  const sheet = sheets[active] ?? sheets[0];

  useImperativeHandle(
    ref,
    () => ({
      scrollToPage() {
        if (scrollRef.current) {
          scrollRef.current.scrollTop = 0;
        }
      },
      scrollToHighlight: () => false,
    }),
    [],
  );

  useEffect(() => {
    if (focusAfterLoad?.sheet !== active) {
      return;
    }
    const target =
      focusAfterLoad.target === "grid" ? scrollRef.current : noticeRef.current;
    // A sheet with no rows before has no grid until its new rows are drawn.
    if (target) {
      target.focus();
      setFocusAfterLoad(null);
    }
  });

  const setLoading = (index: number, loading: boolean) =>
    setLoadingSheets((previous) => {
      const next = new Set(previous);
      if (loading) {
        next.add(index);
      } else {
        next.delete(index);
      }
      return next;
    });

  const loadAll = async (index: number, button: HTMLElement) => {
    setLoading(index, true);
    let failure: SpreadsheetFailure | null;
    try {
      failure = await onLoadAll(index);
    } finally {
      setLoading(index, false);
    }
    // A focused button that React removed leaves focus on the body.
    const buttonHadFocus =
      document.activeElement === button ||
      (!button.isConnected && document.activeElement === document.body);
    setLoadFailures((previous) => {
      const next = new Map(previous);
      if (failure) {
        next.set(index, failure.kind);
      } else {
        next.delete(index);
      }
      return next;
    });
    const buttonStays = failure?.kind === "stopped";
    if (buttonHadFocus && !buttonStays && activeRef.current === index) {
      setFocusAfterLoad({ sheet: index, target: failure ? "notice" : "grid" });
    }
  };

  if (!sheet) {
    return null;
  }
  const showGrid =
    sheet.kind === "grid" && sheet.rowCount > 0 && sheet.columnCount > 0;
  const cutShort =
    sheet.kind === "grid" && (sheet.truncated || Boolean(sheet.sizeLimited));

  return (
    <Tabs
      variant="segmented"
      value={String(active)}
      onValueChange={(value) => setActive(Number(value))}
      className="ui:h-full ui:min-h-0"
    >
      <TabsContent
        value={String(active)}
        onKeyDown={onKeyDown}
        className="ui:flex ui:min-h-0 ui:flex-1 ui:flex-col"
      >
        {cutShort && (
          <TruncationNotice
            key={`notice:${active}`}
            sheet={sheet}
            ref={noticeRef}
            failure={loadFailures.get(active) ?? restartFailures.get(active)}
            loading={loadingSheets.has(active)}
            onLoadAll={(button) => loadAll(active, button)}
          />
        )}
        {showGrid ? (
          <SheetGrid
            key={`grid:${active}`}
            sheet={sheet}
            index={active}
            readBlock={readBlock}
            scrollRef={scrollRef}
          />
        ) : (
          // A sheet cut short before its first cell has only the notice.
          !cutShort && (
            <div className="ui:min-h-0 ui:flex-1">
              <SheetMessage sheet={sheet} />
            </div>
          )
        )}
      </TabsContent>
      <div className="ui:flex ui:items-center ui:border-t ui:border-border ui:bg-muted ui:px-2 ui:py-1">
        <TabsList
          aria-label="Sheets"
          className="ui:max-w-full ui:overflow-x-auto"
        >
          {sheets.map((entry, index) => (
            <TabsTrigger
              // Sheet names are unique within a workbook, but positions are what the worker uses.
              // biome-ignore lint/suspicious/noArrayIndexKey: a sheet's position is its identity
              key={index}
              value={String(index)}
              className={cn(entry.hidden && "ui:italic")}
              title={
                entry.hidden ? `${entry.name} (hidden in Excel)` : entry.name
              }
            >
              {entry.name}
            </TabsTrigger>
          ))}
        </TabsList>
        {omittedSheets > 0 && (
          <span className="ui:ml-2 ui:shrink-0 ui:text-caption ui:text-muted-foreground">
            {omittedSheets === 1
              ? "1 more sheet not shown"
              : `${omittedSheets.toLocaleString()} more sheets not shown`}
          </span>
        )}
      </div>
    </Tabs>
  );
}
