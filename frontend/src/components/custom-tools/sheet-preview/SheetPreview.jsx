import { useVirtualizer } from "@tanstack/react-virtual";
import {
  DEFAULT_COLUMN_PX,
  DEFAULT_ROW_PX,
  MAX_FILE_BYTES,
  MAX_LOAD_ALL_ROWS,
  MAX_UNPACKED_BYTES,
} from "@v1";
import { Info } from "lucide-react";
import PropTypes from "prop-types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { SpinnerLoader } from "../../widgets/spinner-loader/SpinnerLoader";
import { useSpreadsheet } from "./useSpreadsheet";

const HEADER_PX = 24;
const BLOCK_ROWS = 100;
const BLOCK_COLUMNS = 50;
const MAX_CACHED_BLOCKS = 200;
/**
 * Characters of cell text kept per sheet in blocks out of view. The blocks
 * in view are kept whatever their size: the cells in view and at most
 * MAX_MERGE_BLOCKS for merges, each at most MAX_BLOCK_TEXT characters, so
 * 16 merge blocks add at most 4,000,000.
 */
const MAX_CACHED_CHARS = 20_000_000;
/**
 * Most merges drawn at once, and most blocks read for their text. A merge
 * reaching a sheet's far corner is in view from anywhere below and right of
 * it, so a file can put every merge in view together.
 */
const MAX_MERGES_SHOWN = 500;
const MAX_MERGE_BLOCKS = 16;

/** Excel's name for a 0-based column: A, …, Z, AA, … */
function columnName(index) {
  let name = "";
  for (let n = index + 1; n > 0; n = Math.floor((n - 1) / 26)) {
    name = String.fromCharCode(65 + ((n - 1) % 26)) + name;
  }
  return name;
}

/** Where each row or column starts, and where the last one ends. */
function offsets(count, sizes, fallback) {
  const out = new Float64Array(count + 1);
  for (let i = 0; i < count; i += 1) {
    out[i + 1] = out[i] + (sizes[i] ?? fallback);
  }
  return out;
}

/** The sheet the preview opens on: the first one Excel would show. */
function firstShown(sheets) {
  const index = sheets.findIndex((sheet) => !sheet.hidden);
  return index === -1 ? 0 : index;
}

function megabytes(bytes) {
  return `${Math.round(bytes / (1024 * 1024))} MB`;
}

const panel =
  "flex h-full min-h-48 flex-col items-center justify-center gap-2 p-6 text-center text-sm text-muted-foreground";
const panelTitle = "m-0 text-base font-semibold text-foreground";

/** What the preview says when a spreadsheet can't be shown, and whether to offer a retry. */
function failureText(failure) {
  switch (failure.kind) {
    case "encrypted":
      return [
        "This spreadsheet is password-protected",
        "Password-protected spreadsheets can't be previewed.",
        false,
      ];
    case "too-large":
      return [
        "This spreadsheet is too large to preview",
        failure.limit === "file"
          ? `Files over ${megabytes(MAX_FILE_BYTES)} can't be previewed.`
          : `It unpacks to more than ${megabytes(MAX_UNPACKED_BYTES)}, which is too much to preview.`,
        false,
      ];
    case "unsupported":
      return [
        "This file can't be previewed",
        "It isn't a spreadsheet the viewer can read, or it is damaged.",
        false,
      ];
    case "timeout":
      return [
        "The spreadsheet took too long to open",
        "It may be too large or too complex to preview.",
        true,
      ];
    case "stopped":
      return [
        "The spreadsheet didn't load",
        "The spreadsheet viewer stopped.",
        true,
      ];
    default:
      return ["The spreadsheet didn't load", failure.message, true];
  }
}

function FailurePanel({ failure, onRetry }) {
  const [title, detail, canRetry] = failureText(failure);
  return (
    <div className={panel} role="alert">
      <p className={panelTitle}>{title}</p>
      <p className="m-0">{detail}</p>
      <p className="m-0">The Raw View tab shows the extracted text.</p>
      {canRetry && (
        <Button size="sm" variant="outline" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

FailurePanel.propTypes = {
  failure: PropTypes.object.isRequired,
  onRetry: PropTypes.func.isRequired,
};

function SheetMessage({ sheet }) {
  let title = "This sheet is empty";
  let detail = "There are no cells to show.";
  if (sheet.kind === "chart") {
    title = "This sheet is a chart";
    detail = "Charts can't be previewed.";
  } else if (sheet.kind === "unreadable") {
    title = "This sheet couldn't be read";
    detail = "The file names it, but it holds nothing the viewer can read.";
  }
  return (
    <div className={panel}>
      <p className={panelTitle}>{title}</p>
      <p className="m-0">{detail}</p>
    </div>
  );
}

SheetMessage.propTypes = {
  sheet: PropTypes.object.isRequired,
};

function noticeTitle(sheet) {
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

function loadAllFailureText(kind) {
  if (kind === "timeout") {
    return "Loading all rows took too long.";
  }
  return kind === "stopped"
    ? "The viewer restarted before all rows loaded."
    : "The rest of this sheet couldn't be read.";
}

const NO_FAILURES = new Map();

function TruncationNotice({ sheet, failure, loading, onLoadAll, ref }) {
  const canLoadAll = sheet.loadable;
  // Nothing is wrong with a sheet whose load the viewer's restart cut off.
  const showButton = canLoadAll && (!failure || failure === "stopped");
  const loadAll = (event) => {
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
    <output
      ref={ref}
      tabIndex={-1}
      className="m-2 flex items-start gap-2 rounded-md border border-border bg-muted px-3 py-2 text-sm"
    >
      <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-medium text-foreground">
          {noticeTitle(sheet)}
        </span>
        <span className="text-muted-foreground">{detail}</span>
        {showButton && (
          <Button
            size="xs"
            variant="outline"
            disabled={loading}
            onClick={loadAll}
          >
            {loading ? "Loading all rows…" : "Load all rows"}
          </Button>
        )}
      </div>
    </output>
  );
}

TruncationNotice.propTypes = {
  sheet: PropTypes.object.isRequired,
  failure: PropTypes.string,
  loading: PropTypes.bool.isRequired,
  onLoadAll: PropTypes.func.isRequired,
  ref: PropTypes.oneOfType([PropTypes.func, PropTypes.object]),
};

const headerCell =
  "absolute box-border flex items-center justify-center border-r border-b border-border bg-muted text-xs text-muted-foreground";
const bodyCell =
  "absolute box-border block overflow-hidden text-ellipsis whitespace-nowrap border-r border-b border-border px-1.5";

/**
 * The cells of one sheet. Rows and columns are both virtualised, so only the
 * cells in view are in the DOM, and their text is fetched from the worker a
 * block at a time. The row and column headers sit outside the scrolling body
 * and follow it, so they stay in view on both axes.
 */

function lineOf(item) {
  return { index: item.index, start: item.start, size: item.size };
}

function lineAt(starts, index) {
  return {
    index,
    start: starts[index],
    size: starts[index + 1] - starts[index],
  };
}

/** The block holding a cell's text. */
function blockOf(row, column) {
  return `${Math.floor(row / BLOCK_ROWS)}:${Math.floor(column / BLOCK_COLUMNS)}`;
}

/**
 * The merges in view to draw: those whose first cell is nearest the view,
 * within MAX_MERGES_SHOWN and MAX_MERGE_BLOCKS.
 */
function nearestMerges(inView, firstRow, firstColumn) {
  if (inView.length <= MAX_MERGES_SHOWN) {
    const blocks = new Set(inView.map((m) => blockOf(m.top, m.left)));
    if (blocks.size <= MAX_MERGE_BLOCKS) {
      return inView;
    }
  }
  const distance = (merge) =>
    Math.max(0, firstRow - merge.top) + Math.max(0, firstColumn - merge.left);
  const shown = [];
  const blocks = new Set();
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

function SheetGrid({ sheet, index, readBlock }) {
  const bodyRef = useRef(null);
  const columnHeaderRef = useRef(null);
  const rowHeaderRef = useRef(null);
  const blocksRef = useRef(new Map());
  const charsRef = useRef(new Map());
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
  const wantedRef = useRef(new Set());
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
          (merge) =>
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
    const wanted = new Set();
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
    const evictable = (arrived) => {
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
        // A failed block stays out of the cache; the preview shows the failure.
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

  const textAt = (row, column) => {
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

  const totalWidth = columns.getTotalSize();
  // The table's rows and cells, in order: those in view, plus the first cell
  // of each merge in view, which holds its text. The merged box is hidden
  // from assistive technology, so that cell must be in the table even when
  // its row or column has scrolled out of the rendered range.
  const tableRows = [];
  {
    const viewColumns = visibleColumns.map(lineOf);
    const byRow = new Map();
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
      const entry = byRow.get(index);
      entry.cells.sort((x, y) => x.index - y.index);
      tableRows.push(entry);
    }
  }

  return (
    <div className="relative min-h-0 flex-1 overflow-hidden bg-background text-xs text-foreground">
      <div
        aria-hidden="true"
        className={cn(headerCell, "top-0 left-0 z-30")}
        style={{ width: rowHeaderPx, height: HEADER_PX }}
      />
      <div
        aria-hidden="true"
        className="absolute top-0 right-0 z-20 overflow-hidden"
        style={{ left: rowHeaderPx, height: HEADER_PX }}
      >
        <div ref={columnHeaderRef} className="relative h-full">
          {visibleColumns.map((column) => (
            <div
              key={column.key}
              className={cn(headerCell, "top-0")}
              style={{
                left: column.start,
                width: column.size,
                height: HEADER_PX,
              }}
            >
              {columnName(column.index)}
            </div>
          ))}
        </div>
      </div>
      <div
        aria-hidden="true"
        className="absolute bottom-0 left-0 z-20 overflow-hidden"
        style={{ top: HEADER_PX, width: rowHeaderPx }}
      >
        <div ref={rowHeaderRef} className="relative w-full">
          {visibleRows.map((row) => (
            <div
              key={row.key}
              className={cn(headerCell, "left-0")}
              style={{ top: row.start, height: row.size, width: rowHeaderPx }}
            >
              {row.index + 1}
            </div>
          ))}
        </div>
      </div>
      <section
        ref={bodyRef}
        aria-label={`Sheet ${sheet.name}`}
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable region must be focusable
        tabIndex={0}
        onScroll={onScroll}
        className="absolute right-0 bottom-0 overflow-auto outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        style={{ left: rowHeaderPx, top: HEADER_PX }}
      >
        {/* A real table for assistive technology, laid out as blocks so only
            the rows and cells in view need to exist. */}
        <table
          aria-label={sheet.name}
          aria-rowcount={rowCount}
          aria-colcount={columnCount}
          className="relative block border-collapse"
          style={{ width: totalWidth, height: rows.getTotalSize() }}
        >
          <tbody className="block">
            {tableRows.map(({ row, cells }) => (
              <tr
                key={row.index}
                aria-rowindex={row.index + 1}
                className="absolute left-0 block"
                style={{ top: row.start, height: row.size, width: totalWidth }}
              >
                {cells.map((column) => (
                  <td
                    key={column.index}
                    aria-colindex={column.index + 1}
                    className={cn(bodyCell, "top-0")}
                    style={{
                      left: column.start,
                      width: column.size,
                      height: row.size,
                      lineHeight: `${row.size}px`,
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
          className="pointer-events-none absolute top-0 left-0"
        >
          {visibleMerges.map((merge) => (
            <div
              key={`${merge.top}:${merge.left}`}
              data-merge=""
              className={cn(bodyCell, "z-10 bg-background text-center")}
              style={{
                top: rowStarts[merge.top],
                left: columnStarts[merge.left],
                width: columnStarts[merge.right + 1] - columnStarts[merge.left],
                height: rowStarts[merge.bottom + 1] - rowStarts[merge.top],
                lineHeight: `${rowStarts[merge.top + 1] - rowStarts[merge.top]}px`,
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

SheetGrid.propTypes = {
  sheet: PropTypes.object.isRequired,
  index: PropTypes.number.isRequired,
  readBlock: PropTypes.func.isRequired,
};

/**
 * A spreadsheet's sheets: one sheet's cells at a time, with a tab per sheet
 * below them, as in Excel. Read-only. While the cells have focus, the arrow
 * keys and PageUp/PageDown scroll.
 */
function SheetTabs({
  sheets,
  readBlock,
  onLoadAll,
  restartFailures = NO_FAILURES,
  omittedSheets = 0,
}) {
  const [active, setActive] = useState(() => firstShown(sheets));
  // Why "Load all" failed, by sheet; that sheet keeps the rows it has.
  const [loadFailures, setLoadFailures] = useState(() => new Map());
  // Sheets whose "Load all" is still running, kept here so a sheet switch
  // does not forget one and send it twice.
  const [loadingSheets, setLoadingSheets] = useState(() => new Set());
  // Where focus goes once a "Load all" started from its button settles.
  const [focusAfterLoad, setFocusAfterLoad] = useState(null);
  const sheet = sheets[active] ?? sheets[0];
  const panelRef = useRef(null);
  const noticeRef = useRef(null);
  const activeRef = useRef(active);
  activeRef.current = active;

  useEffect(() => {
    if (focusAfterLoad?.sheet !== active) {
      return;
    }
    const target =
      focusAfterLoad.target === "grid"
        ? panelRef.current?.querySelector("section")
        : noticeRef.current;
    // A sheet with no rows before has no grid until its new rows are drawn.
    if (target) {
      target.focus();
      setFocusAfterLoad(null);
    }
  });

  const setLoading = (index, loading) =>
    setLoadingSheets((previous) => {
      const next = new Set(previous);
      if (loading) {
        next.add(index);
      } else {
        next.delete(index);
      }
      return next;
    });

  const loadAll = async (index, button) => {
    setLoading(index, true);
    let failure;
    try {
      failure = await onLoadAll(index);
    } finally {
      setLoading(index, false);
    }
    // A focused button that is removed or disabled leaves focus on the body.
    const buttonHadFocus =
      document.activeElement === button ||
      (document.activeElement === document.body &&
        (!button.isConnected || button.disabled));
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

  const tabKeys = {
    ArrowRight: (position) => (position + 1) % sheets.length,
    ArrowLeft: (position) => (position - 1 + sheets.length) % sheets.length,
    Home: () => 0,
    End: () => sheets.length - 1,
  };
  const onTabKeyDown = (event) => {
    const move = tabKeys[event.key];
    if (!move) {
      return;
    }
    event.preventDefault();
    const next = move(active);
    setActive(next);
    event.currentTarget.querySelectorAll('[role="tab"]')[next]?.focus();
  };

  if (!sheet) {
    return null;
  }
  const showGrid =
    sheet.kind === "grid" && sheet.rowCount > 0 && sheet.columnCount > 0;
  const cutShort =
    sheet.kind === "grid" && (sheet.truncated || Boolean(sheet.sizeLimited));

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div
        ref={panelRef}
        role="tabpanel"
        aria-label={sheet.name}
        className="flex min-h-0 flex-1 flex-col outline-none"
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
          />
        ) : (
          // A sheet cut short before its first cell has only the notice.
          !cutShort && (
            <div className="min-h-0 flex-1">
              <SheetMessage sheet={sheet} />
            </div>
          )
        )}
      </div>
      <div
        role="tablist"
        aria-label="Sheets"
        onKeyDown={onTabKeyDown}
        className="flex shrink-0 gap-1 overflow-x-auto border-t border-border bg-muted px-2 py-1"
      >
        {sheets.map((entry, position) => (
          <button
            // Sheet names are unique within a workbook, but positions are what the worker uses.
            // biome-ignore lint/suspicious/noArrayIndexKey: a sheet's position is its identity
            key={position}
            type="button"
            role="tab"
            aria-selected={position === active}
            tabIndex={position === active ? 0 : -1}
            title={
              entry.hidden ? `${entry.name} (hidden in Excel)` : entry.name
            }
            onClick={() => setActive(position)}
            className={cn(
              "shrink-0 cursor-pointer rounded-md px-3 py-1 text-sm whitespace-nowrap text-muted-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
              position === active &&
                "bg-background font-medium text-foreground shadow-sm",
              entry.hidden && "italic",
            )}
          >
            {entry.name}
          </button>
        ))}
        {omittedSheets > 0 && (
          <span className="ml-2 shrink-0 self-center text-xs text-muted-foreground">
            {omittedSheets === 1
              ? "1 more sheet not shown"
              : `${omittedSheets.toLocaleString()} more sheets not shown`}
          </span>
        )}
      </div>
    </div>
  );
}

SheetTabs.propTypes = {
  sheets: PropTypes.array.isRequired,
  readBlock: PropTypes.func.isRequired,
  onLoadAll: PropTypes.func.isRequired,
  restartFailures: PropTypes.instanceOf(Map),
  omittedSheets: PropTypes.number,
};

/**
 * Prompt Studio's preview of an Excel file. The file is parsed in a worker by
 * the parser v1 uses, so both versions enforce the same limits.
 */
function SheetPreview({ source, open }) {
  const { state, retry, rows, loadAll, loadFailures, omittedSheets } =
    useSpreadsheet(source, open);

  if (state.status === "failed") {
    return <FailurePanel failure={state.failure} onRetry={retry} />;
  }
  if (state.status !== "ready") {
    return <SpinnerLoader text="Opening the spreadsheet…" />;
  }
  return (
    <SheetTabs
      sheets={state.sheets}
      readBlock={rows}
      onLoadAll={loadAll}
      restartFailures={loadFailures}
      omittedSheets={omittedSheets}
    />
  );
}

SheetPreview.propTypes = {
  source: PropTypes.shape({
    kind: PropTypes.oneOf(["spreadsheet"]).isRequired,
    data: PropTypes.oneOfType([
      PropTypes.instanceOf(ArrayBuffer),
      PropTypes.instanceOf(Uint8Array),
    ]).isRequired,
    format: PropTypes.oneOf(["xlsx", "xlsm", "xls", "ods"]).isRequired,
    name: PropTypes.string,
  }),
  open: PropTypes.func,
};

export { columnName, MAX_MERGE_BLOCKS, MAX_MERGES_SHOWN, SheetPreview };
