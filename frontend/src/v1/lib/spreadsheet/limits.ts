/*
 * Every limit the spreadsheet preview enforces, in one place. SheetJS has no
 * limits of its own: a small file can unpack to gigabytes, claim a sheet of
 * 99,999,999 rows, or take minutes to parse. These keep a hostile or merely
 * huge file from freezing the tab or exhausting its memory.
 */

/** Files above this are not previewed at all. */
export const MAX_FILE_BYTES = 30 * 1024 * 1024;

/** The most a zip-based file (xlsx, xlsm, ods) may unpack to. */
export const MAX_UNPACKED_BYTES = 100 * 1024 * 1024;

/**
 * Cells an ods's repeat attributes may add. LibreOffice writes identical
 * rows once with a repeat count; a crafted file asks for millions.
 */
export const MAX_REPEATED_CELLS = 1_000_000;

/**
 * Characters of text an ods may make SheetJS build beyond its own: the text
 * of repeated cells is copied into each, and a paragraph closed twice is
 * read twice. A crafted file asks for gigabytes.
 */
export const MAX_ODS_TEXT = 50_000_000;

/**
 * Spaces an ods's `text:s` elements may ask for in all. SheetJS builds each
 * run with an array as long as the run.
 */
export const MAX_ODS_SPACES = 5_000_000;

/** Rows read from each sheet on open; a longer sheet says it was cut short. */
export const DEFAULT_SHEET_ROWS = 10_000;

/** Rows "Load all" reads from one sheet; past this it stays cut short. */
export const MAX_LOAD_ALL_ROWS = 500_000;

/** Cells one block read may return; the viewer reads 100 x 50 at a time. */
export const MAX_BLOCK_CELLS = 50_000;

/**
 * Characters of a cell's text a block read returns. The grid shows one line,
 * and a file can repeat a 32,767-character string in every cell.
 */
export const MAX_CELL_TEXT = 1_000;

/**
 * Characters one block read returns in all. A block of long cells has its
 * cells cut evenly to fit, so the blocks the viewer keeps in view stay small.
 */
export const MAX_BLOCK_TEXT = 250_000;

/** Sheets kept from a workbook; a small file can declare 100,000. */
export const MAX_SHEETS = 1_000;

/** Sizes in CSS px where the file sets none: about Excel's at 100%. */
export const DEFAULT_COLUMN_PX = 96;
export const DEFAULT_ROW_PX = 24;

/**
 * The tallest and widest a sheet's grid may be, in CSS px. Browsers stop
 * laying out an element past a size of their own (Firefox at about
 * 17,900,000 px, Chrome at about 33,500,000), and the rows and columns past
 * it can't be scrolled to.
 */
export const MAX_GRID_PX = 15_000_000;

/** Merged ranges kept per sheet; a file may declare millions. */
export const MAX_MERGES = 10_000;

/** Excel's own sheet size. A claimed range past it is clamped. */
export const EXCEL_MAX_ROWS = 1_048_576;
export const EXCEL_MAX_COLUMNS = 16_384;

/** How long the worker may take, in ms, before it is terminated. */
export const OPEN_TIMEOUT_MS = 15_000;
export const ROWS_TIMEOUT_MS = 15_000;
export const LOAD_ALL_TIMEOUT_MS = 60_000;

/** The most an ods manifest may inflate to while checking for encryption. */
export const MAX_MANIFEST_BYTES = 1024 * 1024;
