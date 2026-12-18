import type { SpreadsheetFormat } from "./types";

const BY_TYPE: ReadonlyMap<string, SpreadsheetFormat> = new Map([
  ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"],
  ["application/vnd.ms-excel.sheet.macroenabled.12", "xlsm"],
  ["application/vnd.ms-excel", "xls"],
  ["application/vnd.oasis.opendocument.spreadsheet", "ods"],
]);

/**
 * Containers that libmagic reports for more than one format: an Office file
 * it can't place (a CFB is also a .doc, a zip also a .docx). The name decides.
 */
const CONTAINER_TYPES = new Set([
  "application/cdfv2",
  "application/x-ole-storage",
  "application/zip",
  "application/octet-stream",
]);

const BY_EXTENSION: ReadonlyMap<string, SpreadsheetFormat> = new Map([
  ["xlsx", "xlsx"],
  ["xlsm", "xlsm"],
  ["xls", "xls"],
  ["ods", "ods"],
]);

function extensionOf(name: string | undefined): string {
  const dot = name?.lastIndexOf(".") ?? -1;
  return dot < 0 || name === undefined ? "" : name.slice(dot + 1).toLowerCase();
}

/** The spreadsheet format of a file, or null when it isn't one the preview reads. */
export function spreadsheetFormatOf(
  contentType: string,
  name?: string,
): SpreadsheetFormat | null {
  const type = contentType.split(";")[0].trim().toLowerCase();
  const known = BY_TYPE.get(type);
  if (known) {
    return known;
  }
  return CONTAINER_TYPES.has(type)
    ? (BY_EXTENSION.get(extensionOf(name)) ?? null)
    : null;
}
