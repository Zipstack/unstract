/** The spreadsheet formats the preview reads. */
export type SpreadsheetFormat = "xlsx" | "xlsm" | "xls" | "ods";

/**
 * A spreadsheet to show, as bytes already in memory. Fetching is the caller's
 * job (a service), as for every other request in v1; the bytes are copied
 * before they go to the worker, so the caller's copy stays usable.
 */
export interface SpreadsheetSource {
  kind: "spreadsheet";
  data: ArrayBuffer | Uint8Array;
  format: SpreadsheetFormat;
  /** The file's name, for messages. */
  name?: string;
}

/** A rectangle of cells, 0-based and inclusive at both ends. */
export interface CellRange {
  readonly top: number;
  readonly left: number;
  readonly bottom: number;
  readonly right: number;
}

/**
 * What a sheet is: a grid of cells, a chart sheet (nothing to show as cells),
 * or a sheet the workbook names but the parser could not read.
 */
export type SheetKind = "grid" | "chart" | "unreadable";

export interface SheetMeta {
  readonly name: string;
  readonly kind: SheetKind;
  /** Hidden in Excel; still shown, so nothing in the file is out of sight. */
  readonly hidden: boolean;
  /** Rows available to show. */
  readonly rowCount: number;
  readonly columnCount: number;
  /**
   * Rows the sheet holds: `rowCount` unless cut short, then the size the
   * file claims, or null when that is unknown.
   */
  readonly totalRows: number | null;
  /** The sheet has, or may have, rows past `rowCount`. */
  readonly truncated: boolean;
  /**
   * "Load all" can read more of it: it was cut short by the first read's
   * row limit, not by MAX_LOAD_ALL_ROWS.
   */
  readonly loadable: boolean;
  /**
   * Rows or columns past MAX_GRID_PX were left out: the grid would be taller
   * or wider than a browser can scroll. "Load all" can't bring them in.
   */
  readonly sizeLimited?: boolean;
  readonly merges: readonly CellRange[];
  /** Column widths in CSS px, by column index, where the file sets one. */
  readonly columnWidths: Readonly<Record<number, number>>;
  /** Row heights in CSS px, by row index, where the file sets one. */
  readonly rowHeights: Readonly<Record<number, number>>;
}

export interface WorkbookInfo {
  readonly sheets: readonly SheetMeta[];
  /** Sheets past MAX_SHEETS, left out. */
  readonly omittedSheets?: number;
}

/** Why a spreadsheet could not be shown, in the terms the viewer shows. */
export type SpreadsheetFailure =
  | { kind: "encrypted" }
  | { kind: "too-large"; limit: "file" | "unpacked" }
  | { kind: "unsupported" }
  | { kind: "timeout" }
  /**
   * The viewer stopped before this request was answered, for a reason that
   * is not the request's own: another request timed out, or the worker
   * crashed or never loaded. Opening the file again may well succeed.
   */
  | { kind: "stopped" }
  | { kind: "failed"; message: string };

export class SpreadsheetError extends Error {
  readonly failure: SpreadsheetFailure;

  constructor(failure: SpreadsheetFailure) {
    super(failure.kind === "failed" ? failure.message : failure.kind);
    this.name = "SpreadsheetError";
    this.failure = failure;
  }
}

/** Half-open row and column windows: `[start, end)`. */
export interface BlockRequest {
  readonly sheet: number;
  readonly rowStart: number;
  readonly rowEnd: number;
  readonly columnStart: number;
  readonly columnEnd: number;
}

/** Messages to the worker. `id` pairs each reply with its request. */
export type WorkerRequest =
  | {
      id: number;
      type: "open";
      bytes: ArrayBuffer;
      format: SpreadsheetFormat;
    }
  | ({ id: number; type: "rows" } & BlockRequest)
  | { id: number; type: "loadAll"; sheet: number };

export type WorkerReply =
  | { id: number; ok: true; type: "open"; info: WorkbookInfo }
  | { id: number; ok: true; type: "rows"; rows: string[][] }
  | { id: number; ok: true; type: "loadAll"; sheet: SheetMeta }
  | { id: number; ok: false; failure: SpreadsheetFailure };
