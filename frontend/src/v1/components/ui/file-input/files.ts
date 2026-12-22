/*
 * Pure helpers behind the file inputs: sizes in words, the picker's `accept`
 * rule applied to dropped files, and the queue's item shape.
 */

export type FileStatus =
  | "queued"
  | "uploading"
  | "done"
  | "failed"
  | "rejected";

/** One row of a `MultiFileQueue`. The consumer owns the list and its updates. */
export type FileQueueItem = Readonly<{
  id: string;
  name: string;
  /** Bytes. */
  size: number;
  /** MIME type, when known; picks the type icon with the extension. */
  type?: string;
  status: FileStatus;
  /** 0 to 100 while uploading; leave it out while the total is unknown. */
  progress?: number | null;
  /** Why it failed or was not accepted. */
  error?: string;
}>;

export type FileLimits = Readonly<{
  /** The picker's `accept` syntax: ".pdf,image/*,application/json". */
  accept?: string;
  /** Bytes. */
  maxSize?: number;
  /** False keeps only the first accepted file. Default true. */
  multiple?: boolean;
}>;

/** `folder` comes from the Dropzone only: a `File` does not say it is one. */
export type RejectionCode = "type" | "size" | "count" | "folder";

export type RejectedFile = Readonly<{
  file: File;
  code: RejectionCode;
  /**
   * A sentence ready to show. Every reason names the file but the
   * count reason ("Only one file can be added.") does not.
   */
  reason: string;
}>;

export type FilePartition = Readonly<{
  accepted: readonly File[];
  rejected: readonly RejectedFile[];
}>;

const KB = 1024;
const UNITS = ["KB", "MB", "GB"] as const;

const rounded = (value: number, unit: number) =>
  unit === 0 ? Math.round(value) : Number(value.toFixed(1));

/** "512 B", "2 KB", "1.3 MB", "200 MB". */
export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < KB) {
    return `${Number.isFinite(bytes) && bytes > 0 ? bytes : 0} B`;
  }
  let value = bytes / KB;
  let unit = 0;
  // Carry on the rounded value, so 1,048,575 bytes reads "1 MB", not "1024 KB".
  while (rounded(value, unit) >= KB && unit < UNITS.length - 1) {
    value /= KB;
    unit += 1;
  }
  return `${rounded(value, unit)} ${UNITS[unit]}`;
}

function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
}

// `File.type` is the system's guess: empty for some extensions, and a .csv is
// application/vnd.ms-excel on Windows with Excel. The extension answers then.
const TYPE_BY_EXTENSION: ReadonlyMap<string, string> = new Map(
  Object.entries({
    pdf: "application/pdf",
    doc: "application/msword",
    docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    xls: "application/vnd.ms-excel",
    xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ppt: "application/vnd.ms-powerpoint",
    pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    odt: "application/vnd.oasis.opendocument.text",
    ods: "application/vnd.oasis.opendocument.spreadsheet",
    rtf: "application/rtf",
    txt: "text/plain",
    md: "text/markdown",
    csv: "text/csv",
    tsv: "text/tab-separated-values",
    json: "application/json",
    xml: "application/xml",
    yaml: "application/yaml",
    yml: "application/yaml",
    zip: "application/zip",
    png: "image/png",
    jpg: "image/jpeg",
    jpeg: "image/jpeg",
    gif: "image/gif",
    webp: "image/webp",
    bmp: "image/bmp",
    tif: "image/tiff",
    tiff: "image/tiff",
    svg: "image/svg+xml",
  }),
);

/**
 * The browser's `accept` rule, for files that arrive by drop. A MIME type
 * matches the file's own type or the one its extension usually has.
 */
export function matchesAccept(file: File, accept: string | undefined): boolean {
  const tokens = (accept ?? "")
    .split(",")
    .map((token) => token.trim().toLowerCase())
    .filter(Boolean);
  if (tokens.length === 0) {
    return true;
  }
  const name = file.name.toLowerCase();
  const types = [
    file.type.toLowerCase(),
    TYPE_BY_EXTENSION.get(extensionOf(name)) ?? "",
  ];
  return tokens.some((token) => {
    if (token.startsWith(".")) {
      // Longer than the token: a file named ".pdf" has no extension.
      return name.length > token.length && name.endsWith(token);
    }
    if (token === "*/*") {
      return true;
    }
    if (token.endsWith("/*")) {
      return types.some((type) => type.startsWith(token.slice(0, -1)));
    }
    return types.includes(token);
  });
}

function rejection(file: File, limits: FileLimits): RejectedFile | null {
  if (!matchesAccept(file, limits.accept)) {
    return {
      file,
      code: "type",
      reason: `${file.name} is not a supported type.`,
    };
  }
  if (limits.maxSize !== undefined && file.size > limits.maxSize) {
    return {
      file,
      code: "size",
      reason: `${file.name} is larger than ${formatFileSize(limits.maxSize)}.`,
    };
  }
  return null;
}

/** Splits incoming files into those to add and those refused, with why. */
export function partitionFiles(
  files: readonly File[],
  limits: FileLimits,
): FilePartition {
  const single = limits.multiple === false;
  // Pushed, not copied per file: a large drop would take quadratic time.
  const accepted: File[] = [];
  const rejected: RejectedFile[] = [];
  for (const file of files) {
    const refused = rejection(file, limits);
    if (refused) {
      rejected.push(refused);
    } else if (single && accepted.length > 0) {
      rejected.push({
        file,
        code: "count",
        reason: "Only one file can be added.",
      });
    } else {
      accepted.push(file);
    }
  }
  return { accepted, rejected };
}

export type FileKind =
  | "document"
  | "image"
  | "spreadsheet"
  | "archive"
  | "data"
  | "other";

// A Map: a plain object also answers for the names it inherits ("constructor").
const KIND_BY_EXTENSION: ReadonlyMap<string, FileKind> = new Map(
  Object.entries({
    pdf: "document",
    doc: "document",
    docx: "document",
    odt: "document",
    rtf: "document",
    txt: "document",
    md: "document",
    ppt: "document",
    pptx: "document",
    png: "image",
    jpg: "image",
    jpeg: "image",
    gif: "image",
    webp: "image",
    bmp: "image",
    tif: "image",
    tiff: "image",
    svg: "image",
    csv: "spreadsheet",
    tsv: "spreadsheet",
    xls: "spreadsheet",
    xlsx: "spreadsheet",
    ods: "spreadsheet",
    zip: "archive",
    gz: "archive",
    tar: "archive",
    "7z": "archive",
    json: "data",
    xml: "data",
    yaml: "data",
    yml: "data",
  } as const),
);

/** Which type icon a file gets, from its MIME type or else its extension. */
export function fileKind(name: string, type = ""): FileKind {
  if (type.toLowerCase().startsWith("image/")) {
    return "image";
  }
  return KIND_BY_EXTENSION.get(extensionOf(name)) ?? "other";
}

/** The words for each status, in the order the summary counts them. */
export const STATUS_TEXT: Readonly<Record<FileStatus, string>> = {
  done: "Uploaded",
  uploading: "Uploading",
  queued: "Queued",
  failed: "Failed",
  rejected: "Not accepted",
};

const SUMMARY_ORDER: readonly FileStatus[] = [
  "done",
  "uploading",
  "queued",
  "failed",
  "rejected",
];

/** "4 files: 1 uploaded, 1 uploading, 2 failed"; the queue announces it. */
export function queueSummary(items: readonly FileQueueItem[]): string {
  if (items.length === 0) {
    return "No files";
  }
  const parts = SUMMARY_ORDER.flatMap((status) => {
    const count = items.filter((item) => item.status === status).length;
    return count > 0 ? [`${count} ${STATUS_TEXT[status].toLowerCase()}`] : [];
  });
  const noun = items.length === 1 ? "file" : "files";
  return `${items.length} ${noun}: ${parts.join(", ")}`;
}
