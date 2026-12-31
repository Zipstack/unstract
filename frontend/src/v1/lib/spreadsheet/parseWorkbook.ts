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
  set_cptable,
  utils,
  type WorkSheet,
} from "xlsx";
import {
  DEFAULT_COLUMN_PX,
  DEFAULT_ROW_PX,
  DEFAULT_SHEET_ROWS,
  EXCEL_MAX_COLUMNS,
  EXCEL_MAX_ROWS,
  MAX_BLOCK_CELLS,
  MAX_BLOCK_TEXT,
  MAX_CELL_TEXT,
  MAX_GRID_PX,
  MAX_LOAD_ALL_ROWS,
  MAX_MERGES,
  MAX_SHEETS,
} from "./limits";
import { readsAsOds } from "./preflight";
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
/**
 * Narrowest column and shortest row honoured. The grid renders every line in
 * view, so a file claiming 1 px lines would put a whole sheet in the DOM.
 */
const MIN_LINE_PX = 16;

const READ_OPTIONS: ParsingOptions = {
  type: "array",
  dense: true,
  cellFormula: false,
  cellHTML: false,
  // Needed for column widths and row heights. Fills are read too, and
  // unused; SheetJS CE reads no fonts or borders.
  cellStyles: true,
  cellText: true,
  cellDates: false,
  bookVBA: false,
  bookDeps: false,
  WTF: false,
};

/**
 * An ods is read without cell styles. SheetJS reads none from it, but they
 * turn on stub cells, and an ods with stubs builds a cell for every empty
 * or covered cell its repeat attributes name.
 */
function readOptions(bytes: Uint8Array, sheetRows: number): ParsingOptions {
  return readsAsOds(bytes)
    ? { ...READ_OPTIONS, cellStyles: false, sheetStubs: false, sheetRows }
    : { ...READ_OPTIONS, sheetRows };
}

export interface ParsedSheet {
  readonly meta: SheetMeta;
  readonly cells: readonly (readonly (CellObject | undefined)[] | undefined)[];
}

export interface ParsedWorkbook {
  readonly sheets: readonly ParsedSheet[];
  readonly omittedSheets: number;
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
      out[index] = Math.min(Math.max(Math.round(px), MIN_LINE_PX), max);
    }
  });
  return out;
}

/** How many of the first `count` lines fit in MAX_GRID_PX. */
function linesWithin(
  count: number,
  sizes: Readonly<Record<number, number>>,
  fallback: number,
  max: number,
): number {
  if (count * max <= MAX_GRID_PX) {
    return count;
  }
  let total = 0;
  for (let i = 0; i < count; i += 1) {
    total += sizes[i] ?? fallback;
    if (total > MAX_GRID_PX) {
      return i;
    }
  }
  return count;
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
    loadable: false,
    merges: [],
    columnWidths: {},
    rowHeights: {},
  };
}

/** Columns up to and including the last one holding a cell, in `rows`. */
function filledColumns(cells: ParsedSheet["cells"], rows: number): number {
  let columns = 0;
  for (let r = 0; r < rows; r += 1) {
    const row = cells[r];
    if (!row) {
      continue;
    }
    for (let c = row.length - 1; c >= columns; c -= 1) {
      if (row[c] !== undefined) {
        columns = c + 1;
        break;
      }
    }
  }
  return columns;
}

/**
 * Rows and columns reached by the merges whose first cell holds a value and
 * that lie within Excel's size, the rows no further than `rowLimit`. A title
 * merged across empty cells still takes its width.
 */
function mergedExtent(
  sheet: WorkSheet,
  cells: ParsedSheet["cells"],
  rowLimit: number,
): { rows: number; columns: number } {
  let rows = 0;
  let columns = 0;
  for (const [index, merge] of (sheet["!merges"] ?? []).entries()) {
    if (index >= MAX_MERGES) {
      break;
    }
    const { s: start, e: end } = merge;
    if (
      !(start.r >= 0 && start.c >= 0 && start.r < rowLimit) ||
      !(end.r >= start.r && end.c >= start.c) ||
      !(end.r < EXCEL_MAX_ROWS && end.c < EXCEL_MAX_COLUMNS) ||
      cells[start.r]?.[start.c] === undefined
    ) {
      continue;
    }
    rows = Math.max(rows, Math.min(end.r + 1, rowLimit));
    columns = Math.max(columns, end.c + 1);
  }
  return { rows, columns };
}

/** Rows up to and including the last one holding a cell. */
function filledRows(cells: ParsedSheet["cells"]): number {
  for (let r = cells.length - 1; r >= 0; r -= 1) {
    if (cells[r]?.some((cell) => cell !== undefined)) {
      return r + 1;
    }
  }
  return 0;
}

/**
 * Whether a sheet read with a row limit has more rows than it shows. A read
 * that filled the limit may stop mid-sheet; a claim past the limit may be
 * rows beyond a gap, or a file overstating its size. "Load all" settles a
 * claim up to MAX_LOAD_ALL_ROWS; one past it stays unsettled, as no read
 * reaches it. The claim is given as the total only beside a full read,
 * where it is plausible; otherwise the total is unknown.
 */
function cutShort(
  rows: number,
  claimed: number,
  sheetRows: number,
): Pick<SheetMeta, "truncated" | "totalRows" | "loadable"> {
  const loadable = sheetRows < MAX_LOAD_ALL_ROWS;
  if (rows >= sheetRows) {
    return {
      truncated: true,
      totalRows: claimed > rows ? claimed : null,
      loadable,
    };
  }
  if (claimed > sheetRows) {
    return { truncated: true, totalRows: null, loadable };
  }
  return { truncated: false, totalRows: rows, loadable: false };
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
  // `!ref` is no guide to the cells a sheet holds: it is the file's own
  // claim, which can be anything, and SheetJS's ods reader leaves repeated
  // cells out of it. So the grid is as large as the cells SheetJS read, and
  // `!ref` is only the size the sheet claims.
  const shown = extent(sheet["!ref"]);
  const cells = sheet["!data"] ?? [];
  const merged = mergedExtent(sheet, cells, sheetRows);
  const read = Math.min(
    Math.max(filledRows(cells), merged.rows),
    sheetRows,
    EXCEL_MAX_ROWS,
  );
  const filled = Math.min(
    Math.max(filledColumns(cells, read), merged.columns),
    EXCEL_MAX_COLUMNS,
  );
  const columnWidths = sizes(
    sheet["!cols"],
    filled,
    (entry: { wpx?: number }) => entry.wpx,
    MAX_COLUMN_PX,
  );
  const rowHeights = sizes(
    sheet["!rows"],
    read,
    (entry: { hpx?: number }) => entry.hpx,
    MAX_ROW_PX,
  );
  const rows = linesWithin(read, rowHeights, DEFAULT_ROW_PX, MAX_ROW_PX);
  const columns = linesWithin(
    filled,
    columnWidths,
    DEFAULT_COLUMN_PX,
    MAX_COLUMN_PX,
  );
  const claimed = Math.max(extent(sheet["!fullref"]).rows, shown.rows);
  const cut = cutShort(read, claimed, sheetRows);
  const tooTall = rows < read;
  return {
    meta: {
      name,
      kind: "grid",
      hidden,
      rowCount: rows,
      columnCount: columns,
      totalRows: tooTall && !cut.truncated ? read : cut.totalRows,
      truncated: cut.truncated || tooTall,
      loadable: cut.loadable && !tooTall,
      sizeLimited: tooTall || columns < filled,
      merges: clippedMerges(sheet, rows, columns),
      columnWidths,
      rowHeights,
    },
    cells,
  };
}

/** Reads every sheet, each cut to its first `sheetRows` rows. */
export function parseWorkbook(
  bytes: Uint8Array,
  sheetRows: number = DEFAULT_SHEET_ROWS,
): ParsedWorkbook {
  const workbook = read(bytes, readOptions(bytes, sheetRows));
  const states = workbook.Workbook?.Sheets ?? [];
  const names = workbook.SheetNames;
  return {
    sheets: names
      .slice(0, MAX_SHEETS)
      .map((name, index) =>
        toParsedSheet(
          name,
          workbook.Sheets[name],
          Boolean(states[index]?.Hidden),
          sheetRows,
        ),
      ),
    omittedSheets: Math.max(names.length - MAX_SHEETS, 0),
  };
}

/**
 * Reads one sheet again, by position, with a different row limit. SheetJS
 * honours the choice of sheet only for xlsx: an xls or ods read parses every
 * sheet, so every sheet the read produced is returned, by position.
 */
export function parseSheets(
  bytes: Uint8Array,
  index: number,
  sheetRows: number,
): ReadonlyMap<number, ParsedSheet> {
  const workbook = read(bytes, {
    ...readOptions(bytes, sheetRows),
    sheets: index,
  });
  const states = workbook.Workbook?.Sheets ?? [];
  const parsed = new Map<number, ParsedSheet>();
  workbook.SheetNames.forEach((name, position) => {
    if (
      position < MAX_SHEETS &&
      (position === index || workbook.Sheets[name])
    ) {
      parsed.set(
        position,
        toParsedSheet(
          name,
          workbook.Sheets[name],
          Boolean(states[position]?.Hidden),
          sheetRows,
        ),
      );
    }
  });
  return parsed;
}

/**
 * Loads the code page tables an Excel 95 or older xls needs for text outside
 * Latin-1. They are large, so only an xls loads them; the import is cached.
 */
export async function loadCodePages(): Promise<void> {
  set_cptable(await import("xlsx/dist/cpexcel.full.mjs"));
}

export function summarise(workbook: ParsedWorkbook): WorkbookInfo {
  return {
    sheets: workbook.sheets.map((sheet) => sheet.meta),
    omittedSheets: workbook.omittedSheets,
  };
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
 * MAX_CELL_TEXT characters, and all of it to MAX_BLOCK_TEXT: past that each
 * cell is cut to an even share. A block past MAX_BLOCK_CELLS is refused: the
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
  let total = 0;
  let filled = 0;
  for (let r = rowStart; r < rowEnd; r += 1) {
    const source = sheet.cells[r];
    const row: string[] = [];
    for (let c = columnStart; c < columnEnd; c += 1) {
      const text = cellText(source?.[c]).slice(0, MAX_CELL_TEXT);
      total += text.length;
      filled += text ? 1 : 0;
      row.push(text);
    }
    rows.push(row);
  }
  if (total <= MAX_BLOCK_TEXT) {
    return rows;
  }
  const share = Math.floor(MAX_BLOCK_TEXT / filled);
  return rows.map((row) => row.map((text) => text.slice(0, share)));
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
