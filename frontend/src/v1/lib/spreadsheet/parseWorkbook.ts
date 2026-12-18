/*
 * SheetJS in, our model out. The only module that imports SheetJS, and it is
 * imported only by the worker, so SheetJS never reaches the main bundle.
 *
 * Only a cell's display text (`w`) or raw value (`v`) is read. Its HTML
 * (`h`, `sheet_to_html`) never is: it is built from the file's own markup.
 * Formulas are not read at all; the cached result is what Excel shows.
 */
import {
  type CellObject,
  type ParsingOptions,
  read,
  utils,
  type WorkSheet,
} from "xlsx";
import {
  DEFAULT_SHEET_ROWS,
  EXCEL_MAX_COLUMNS,
  EXCEL_MAX_ROWS,
  MAX_BLOCK_CELLS,
  MAX_CELL_TEXT,
  MAX_MERGES,
} from "./limits";
import type {
  BlockRequest,
  CellRange,
  SheetMeta,
  SpreadsheetFailure,
  WorkbookInfo,
} from "./types";

/** Widest column and tallest row honoured, in CSS px; a file can claim any. */
const MAX_COLUMN_PX = 2000;
const MAX_ROW_PX = 1000;

const READ_OPTIONS: ParsingOptions = {
  type: "array",
  dense: true,
  cellFormula: false,
  cellHTML: false,
  // Needed for column widths and row heights; SheetJS CE reads no fonts,
  // fills or borders whatever this says.
  cellStyles: true,
  cellText: true,
  cellDates: false,
  bookVBA: false,
  bookDeps: false,
  WTF: false,
};

export interface ParsedSheet {
  readonly meta: SheetMeta;
  readonly cells: readonly (readonly (CellObject | undefined)[] | undefined)[];
}

export interface ParsedWorkbook {
  readonly sheets: readonly ParsedSheet[];
}

function clamp(value: number, low: number, high: number): number {
  return Math.min(Math.max(value, low), high);
}

/** Rows and columns a range reaches, from A1, clamped to Excel's size. */
function extent(ref: string | undefined): { rows: number; columns: number } {
  if (!ref) {
    return { rows: 0, columns: 0 };
  }
  const { e } = utils.decode_range(ref);
  if (!Number.isFinite(e.r) || !Number.isFinite(e.c) || e.r < 0 || e.c < 0) {
    return { rows: 0, columns: 0 };
  }
  return {
    rows: clamp(e.r + 1, 0, EXCEL_MAX_ROWS),
    columns: clamp(e.c + 1, 0, EXCEL_MAX_COLUMNS),
  };
}

function clippedMerges(
  sheet: WorkSheet,
  rows: number,
  columns: number,
): CellRange[] {
  const merges: CellRange[] = [];
  for (const merge of sheet["!merges"] ?? []) {
    if (merges.length >= MAX_MERGES) {
      break;
    }
    const top = Math.max(0, merge.s.r);
    const left = Math.max(0, merge.s.c);
    if (top >= rows || left >= columns) {
      continue;
    }
    const bottom = Math.min(merge.e.r, rows - 1);
    const right = Math.min(merge.e.c, columns - 1);
    // A single cell, or an inverted range, is not a merge.
    if (bottom < top || right < left || (bottom === top && right === left)) {
      continue;
    }
    merges.push({ top, left, bottom, right });
  }
  return merges;
}

function sizes(
  entries: readonly ({ hidden?: boolean } | undefined)[] | undefined,
  count: number,
  size: (entry: object) => number | undefined,
  max: number,
): Record<number, number> {
  const out: Record<number, number> = {};
  if (!entries) {
    return out;
  }
  // forEach skips the holes of a sparse array; a file may set one far column.
  entries.forEach((entry, index) => {
    if (index >= count || !entry || entry.hidden) {
      return;
    }
    const px = size(entry);
    if (px !== undefined && Number.isFinite(px) && px > 0) {
      out[index] = Math.min(Math.round(px), max);
    }
  });
  return out;
}

function emptyMeta(
  name: string,
  kind: SheetMeta["kind"],
  hidden: boolean,
): SheetMeta {
  return {
    name,
    kind,
    hidden,
    rowCount: 0,
    columnCount: 0,
    totalRows: 0,
    truncated: false,
    merges: [],
    columnWidths: {},
    rowHeights: {},
  };
}

function toParsedSheet(
  name: string,
  sheet: WorkSheet | undefined,
  hidden: boolean,
  sheetRows: number,
): ParsedSheet {
  if (!sheet) {
    return { meta: emptyMeta(name, "unreadable", hidden), cells: [] };
  }
  if (sheet["!type"] === "chart") {
    return { meta: emptyMeta(name, "chart", hidden), cells: [] };
  }
  // Read with a row limit, SheetJS keeps the range the file claims in
  // `!fullref`. For an xlsx, `!ref` then spans only the cells it read, so
  // rows past the limit beyond a gap leave no trace but that claim. The sheet
  // counts as cut short when the limit was reached or the claim goes past
  // it; the grid itself never grows to a claim, which can be anything.
  const shown = extent(sheet["!ref"]);
  const claimed = extent(sheet["!fullref"]);
  const cut = shown.rows >= sheetRows || claimed.rows > sheetRows;
  const totalRows = cut ? Math.max(claimed.rows, shown.rows) : shown.rows;
  const rows = shown.rows;
  return {
    meta: {
      name,
      kind: "grid",
      hidden,
      rowCount: rows,
      columnCount: shown.columns,
      totalRows,
      truncated: totalRows > rows,
      merges: clippedMerges(sheet, rows, shown.columns),
      columnWidths: sizes(
        sheet["!cols"],
        shown.columns,
        (entry: { wpx?: number }) => entry.wpx,
        MAX_COLUMN_PX,
      ),
      rowHeights: sizes(
        sheet["!rows"],
        rows,
        (entry: { hpx?: number }) => entry.hpx,
        MAX_ROW_PX,
      ),
    },
    cells: sheet["!data"] ?? [],
  };
}

/** Reads every sheet, each cut to its first `sheetRows` rows. */
export function parseWorkbook(
  bytes: Uint8Array,
  sheetRows: number = DEFAULT_SHEET_ROWS,
): ParsedWorkbook {
  const workbook = read(bytes, { ...READ_OPTIONS, sheetRows });
  const states = workbook.Workbook?.Sheets ?? [];
  return {
    sheets: workbook.SheetNames.map((name, index) =>
      toParsedSheet(
        name,
        workbook.Sheets[name],
        Boolean(states[index]?.Hidden),
        sheetRows,
      ),
    ),
  };
}

/** Reads one sheet again, by position, with a different row limit. */
export function parseSheet(
  bytes: Uint8Array,
  index: number,
  sheetRows: number,
): ParsedSheet {
  const workbook = read(bytes, { ...READ_OPTIONS, sheetRows, sheets: index });
  const name = workbook.SheetNames[index] ?? "";
  const hidden = Boolean(workbook.Workbook?.Sheets?.[index]?.Hidden);
  return toParsedSheet(name, workbook.Sheets[name], hidden, sheetRows);
}

export function summarise(workbook: ParsedWorkbook): WorkbookInfo {
  return { sheets: workbook.sheets.map((sheet) => sheet.meta) };
}

/** What Excel shows in a cell: its formatted text, else its raw value. */
export function cellText(cell: CellObject | undefined): string {
  if (!cell) {
    return "";
  }
  if (typeof cell.w === "string") {
    return cell.w;
  }
  const value = cell.v;
  if (value === undefined || value === null) {
    return "";
  }
  if (typeof value === "boolean") {
    return value ? "TRUE" : "FALSE";
  }
  if (value instanceof Date) {
    return value.toISOString();
  }
  return String(value);
}

/**
 * The display text of a block of cells, clipped to the sheet, each cut to
 * MAX_CELL_TEXT characters. A block past MAX_BLOCK_CELLS is refused: the
 * viewer asks for small ones, and one string per cell of a whole sheet would
 * exhaust the worker's memory.
 */
export function readBlock(
  sheet: ParsedSheet,
  request: Omit<BlockRequest, "sheet">,
): string[][] {
  const { rowCount, columnCount } = sheet.meta;
  const rowStart = clamp(request.rowStart, 0, rowCount);
  const rowEnd = clamp(request.rowEnd, rowStart, rowCount);
  const columnStart = clamp(request.columnStart, 0, columnCount);
  const columnEnd = clamp(request.columnEnd, columnStart, columnCount);
  if ((rowEnd - rowStart) * (columnEnd - columnStart) > MAX_BLOCK_CELLS) {
    throw new RangeError("block too large");
  }
  const rows: string[][] = [];
  for (let r = rowStart; r < rowEnd; r += 1) {
    const source = sheet.cells[r];
    const row: string[] = [];
    for (let c = columnStart; c < columnEnd; c += 1) {
      row.push(cellText(source?.[c]).slice(0, MAX_CELL_TEXT));
    }
    rows.push(row);
  }
  return rows;
}

/** What a SheetJS error means for the viewer. Its own text is never shown. */
export function failureOf(error: unknown): SpreadsheetFailure {
  const message = error instanceof Error ? error.message : String(error);
  if (/password-protected|encryption/i.test(message)) {
    return { kind: "encrypted" };
  }
  if (/unsupported/i.test(message)) {
    return { kind: "unsupported" };
  }
  return { kind: "failed", message: "This file could not be read." };
}
