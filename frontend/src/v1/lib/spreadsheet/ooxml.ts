/*
 * Checks on an Office Open XML zip (xlsx, xlsm) for markup that makes
 * SheetJS 0.20.3 build far more than the file's bytes:
 *
 * - a hyperlink's range, every address of which becomes a cell
 *   (`parse_ws_xml_hlinks`);
 * - a column range past Excel's columns, every index of which gets an
 *   entry (`parse_ws_xml_cols`);
 * - the binary reader, which expands hyperlink ranges the same way
 *   (`BrtHLink`) and is not checked here, so a zip SheetJS would read with
 *   it is refused. SheetJS takes it for an xlsb workbook
 *   (`parse_zip`), and for any sheet whose target ends in `.bin`
 *   (`parse_ws`).
 *
 * Every entry is scanned for hyperlinks and columns, since a sheet may live
 * at any path the workbook's relationships give. The scan may count more
 * than SheetJS builds, never fewer. Update this file with SheetJS.
 */
import { EXCEL_MAX_COLUMNS, MAX_REPEATED_CELLS } from "./limits";
import type { SpreadsheetFailure } from "./types";
import { attributes } from "./xmlTags";
import {
  readZipEntry,
  sheetjsMayFind,
  type ZipDirectory,
  type ZipEntry,
} from "./zip";

const CONTENT_TYPES = "[Content_Types].xml";

/** The content types SheetJS's `ct2type` files under "workbooks". */
const WORKBOOK_TYPES = new Set(
  [
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
    "application/vnd.ms-excel.sheet.binary.macroEnabled.main",
    "application/vnd.ms-excel.addin.macroEnabled.main+xml",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml",
  ].map((type) => type.toLowerCase()),
);

/** SheetJS's `hlinkregex`, which wants a space after the name. */
const HYPERLINK = /<(?:\w+:)?hyperlink\s[^<>]*>/g;
/** SheetJS's `colregex`. */
const COLUMN = /<(?:\w+:)?col\b[^<>]*[/]?>/g;
const OVERRIDE = /<(?:\w+:)?Override\b[^<>]*>/g;
const RELATIONSHIP = /<(?:\w+:)?Relationship\b[^<>]*>/g;
const SHEET = /<(?:\w+:)?sheet\b[^<>]*>/g;

/** Bytes as SheetJS hands a part to its XML readers: one character each. */
const latin1 = (bytes: Uint8Array) => new TextDecoder("latin1").decode(bytes);

interface Range {
  readonly top: number;
  readonly left: number;
  readonly bottom: number;
  readonly right: number;
}

/** SheetJS's `safe_decode_range`: upper-case columns, rows 1-based. */
function sheetjsRange(ref: string): Range {
  let i = 0;
  const read = (low: number, high: number, base: number, offset: number) => {
    let value = 0;
    let code = 0;
    for (; i < ref.length; i += 1) {
      code = ref.charCodeAt(i) - offset;
      if (code < low || code > high) {
        break;
      }
      value = base * value + code;
    }
    return { value: value - 1, code };
  };
  const left = read(1, 26, 26, 64).value;
  const top = read(0, 9, 10, 48);
  if (i === ref.length || top.code !== 10) {
    return { top: top.value, left, bottom: top.value, right: left };
  }
  i += 1;
  const right = read(1, 26, 26, 64).value;
  const bottom = read(0, 9, 10, 48).value;
  return { top: top.value, left, bottom, right };
}

/** Cells a part's hyperlinks make SheetJS visit and build. */
export function hyperlinkCells(text: string): number {
  let cells = 0;
  for (const [tag] of text.matchAll(HYPERLINK)) {
    const ref = attributes(tag).ref;
    if (!ref) {
      continue;
    }
    const range = sheetjsRange(ref);
    const rows = range.bottom - range.top + 1;
    const columns = range.right - range.left + 1;
    if (rows > 0 && columns > 0) {
      cells += rows * columns;
    }
  }
  return cells;
}

/** Whether a part's columns reach an index Excel has no column for. */
export function columnsOutOfRange(text: string): boolean {
  for (const [tag] of text.matchAll(COLUMN)) {
    const found = attributes(tag);
    const first = Number.parseInt(found.min, 10) - 1;
    const last = Number.parseInt(found.max, 10) - 1;
    if (first <= last && (first < 0 || last >= EXCEL_MAX_COLUMNS)) {
      return true;
    }
  }
  return false;
}

function entriesFor(directory: ZipDirectory, file: string): ZipEntry[] {
  return directory.entries.filter((entry) => sheetjsMayFind(entry.name, file));
}

/** `path` without a leading slash, as `strip_front_slash`. */
const unrooted = (path: string) => path.replace(/^\//, "");

/** The rels file SheetJS reads for a workbook part (`parse_zip`). */
function relsOf(workbook: string): string {
  const slash = workbook.lastIndexOf("/");
  return unrooted(
    `${workbook.slice(0, slash + 1)}_rels/${workbook.slice(slash + 1)}.rels`,
  );
}

async function partText(
  bytes: Uint8Array,
  entry: ZipEntry,
  limit: number,
): Promise<string> {
  return latin1(await readZipEntry(bytes, entry, limit));
}

/**
 * Whether SheetJS would read the workbook, or one of its sheets, with its
 * binary reader.
 */
async function readsBinary(
  bytes: Uint8Array,
  directory: ZipDirectory,
  limit: number,
): Promise<boolean> {
  const workbooks: string[] = [];
  for (const entry of entriesFor(directory, CONTENT_TYPES)) {
    for (const [tag] of (await partText(bytes, entry, limit)).matchAll(
      OVERRIDE,
    )) {
      const found = attributes(tag);
      if (WORKBOOK_TYPES.has((found.ContentType ?? "").toLowerCase())) {
        workbooks.push(found.PartName ?? "");
      }
    }
  }
  if (
    workbooks.some((part) => /bin$/i.test(part)) ||
    entriesFor(directory, "xl/workbook.bin").length > 0
  ) {
    return true;
  }
  workbooks.push("xl/workbook.xml");
  const sheetIds = new Set<string>();
  for (const workbook of workbooks) {
    for (const entry of entriesFor(directory, unrooted(workbook))) {
      for (const [tag] of (await partText(bytes, entry, limit)).matchAll(
        SHEET,
      )) {
        for (const value of Object.values(attributes(tag))) {
          sheetIds.add(value);
        }
      }
    }
  }
  const rels = new Set([
    ...workbooks.map(relsOf),
    "xl/_rels/workbook.xml.rels",
  ]);
  for (const file of rels) {
    for (const entry of entriesFor(directory, file)) {
      for (const [tag] of (await partText(bytes, entry, limit)).matchAll(
        RELATIONSHIP,
      )) {
        const found = attributes(tag);
        if (
          /\.bin$/i.test(found.Target ?? "") &&
          sheetIds.has(found.Id ?? found.id ?? "")
        ) {
          return true;
        }
      }
    }
  }
  return false;
}

/** Null when SheetJS may read the zip, else why it may not. */
export async function ooxmlRefusal(
  bytes: Uint8Array,
  directory: ZipDirectory,
  limit: number,
): Promise<SpreadsheetFailure | null> {
  if (await readsBinary(bytes, directory, limit)) {
    return { kind: "unsupported" };
  }
  let cells = 0;
  for (const entry of directory.entries) {
    const text = await partText(bytes, entry, limit);
    cells += hyperlinkCells(text);
    if (cells > MAX_REPEATED_CELLS || columnsOutOfRange(text)) {
      return { kind: "too-large", limit: "unpacked" };
    }
  }
  return null;
}
