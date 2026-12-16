import type { DocumentSource } from "@v1/lib/pdf/types";
import type { SpreadsheetFormat } from "@v1/lib/spreadsheet/types";

/** A document's original bytes, as the backend sent them. */
export interface DocumentFile {
  readonly data: Uint8Array;
  /** The type the backend detected from the content, not the browser's guess. */
  readonly contentType: string;
  /** The uploaded file name, when known. */
  readonly name?: string;
}

/** How the document viewer shows a file. */
export type DocumentKind =
  | { kind: "pdf" }
  | { kind: "spreadsheet"; format: SpreadsheetFormat }
  | { kind: "text" }
  | { kind: "image" };

const BY_TYPE: Readonly<Record<string, DocumentKind>> = {
  "application/pdf": { kind: "pdf" },
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
    kind: "spreadsheet",
    format: "xlsx",
  },
  "application/vnd.ms-excel.sheet.macroenabled.12": {
    kind: "spreadsheet",
    format: "xlsm",
  },
  "application/vnd.ms-excel": { kind: "spreadsheet", format: "xls" },
  "application/vnd.oasis.opendocument.spreadsheet": {
    kind: "spreadsheet",
    format: "ods",
  },
  "text/plain": { kind: "text" },
  "text/csv": { kind: "text" },
  "image/jpeg": { kind: "image" },
  "image/png": { kind: "image" },
};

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

const BY_EXTENSION: Readonly<Record<string, SpreadsheetFormat>> = {
  xlsx: "xlsx",
  xlsm: "xlsm",
  xls: "xls",
  ods: "ods",
};

function extensionOf(name: string | undefined): string {
  const dot = name?.lastIndexOf(".") ?? -1;
  return dot < 0 || name === undefined ? "" : name.slice(dot + 1).toLowerCase();
}

/**
 * Which viewer shows a file of this type, or null when none can (a Word or
 * PowerPoint file, which is previewed through its converted PDF instead).
 * MIME types are compared without case or parameters; a generic container
 * type falls back to the file's extension, and only for spreadsheets.
 */
export function documentKindOf(
  contentType: string,
  name?: string,
): DocumentKind | null {
  const type = contentType.split(";")[0].trim().toLowerCase();
  const known = BY_TYPE[type];
  if (known) {
    return known;
  }
  if (!CONTAINER_TYPES.has(type)) {
    return null;
  }
  const format = BY_EXTENSION[extensionOf(name)];
  return format ? { kind: "spreadsheet", format } : null;
}

/**
 * The viewer source for a file, or null when the viewer can't show it. An
 * image needs a URL for its bytes (see `useDocumentSource`); without one an
 * image is null too.
 */
export function documentSourceFor(
  file: DocumentFile,
  imageUrl?: string,
): DocumentSource | null {
  const kind = documentKindOf(file.contentType, file.name);
  switch (kind?.kind) {
    case "pdf":
      return { kind: "data", data: file.data };
    case "spreadsheet":
      return {
        kind: "spreadsheet",
        data: file.data,
        format: kind.format,
        name: file.name,
      };
    case "text":
      return { kind: "text", text: new TextDecoder().decode(file.data) };
    case "image":
      return imageUrl === undefined
        ? null
        : { kind: "image", url: imageUrl, alt: file.name };
    default:
      return null;
  }
}
