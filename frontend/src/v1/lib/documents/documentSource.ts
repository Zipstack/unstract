import type { DocumentSource } from "@v1/lib/pdf/types";
import { spreadsheetFormatOf } from "@v1/lib/spreadsheet/format";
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
  "text/plain": { kind: "text" },
  "text/csv": { kind: "text" },
  "image/jpeg": { kind: "image" },
  "image/png": { kind: "image" },
};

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
  const known = BY_TYPE[contentType.split(";")[0].trim().toLowerCase()];
  if (known) {
    return known;
  }
  const format = spreadsheetFormatOf(contentType, name);
  return format ? { kind: "spreadsheet", format } : null;
}

/**
 * A text file's characters. The backend sends no charset, so a byte order
 * mark picks UTF-16, else the bytes are read as UTF-8, and as Windows-1252
 * (what Excel on Windows saves a CSV in) when they are not valid UTF-8.
 */
export function decodeText(data: Uint8Array): string {
  if (data[0] === 0xff && data[1] === 0xfe) {
    return new TextDecoder("utf-16le").decode(data);
  }
  if (data[0] === 0xfe && data[1] === 0xff) {
    return new TextDecoder("utf-16be").decode(data);
  }
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(data);
  } catch {
    return new TextDecoder("windows-1252").decode(data);
  }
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
      return { kind: "text", text: decodeText(file.data) };
    case "image":
      return imageUrl === undefined
        ? null
        : { kind: "image", url: imageUrl, alt: file.name };
    default:
      return null;
  }
}
