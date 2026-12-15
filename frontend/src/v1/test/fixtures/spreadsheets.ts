/*
 * Spreadsheet fixtures for the spreadsheet preview (UN-4675), built in memory
 * with SheetJS rather than committed as binaries. The research found SheetJS
 * reads files written by LibreOffice the same way; files saved by Excel itself
 * are still to be checked by hand.
 */
import { CFB, type CellObject, utils, type WorkBook, write } from "xlsx";

export type FixtureFormat = "xlsx" | "xlsm" | "xls" | "ods";

const BOOK_TYPES = {
  xlsx: "xlsx",
  xlsm: "xlsm",
  xls: "biff8",
  ods: "ods",
} as const;

/**
 * Two sheets, "Data" and "Empty". Row 2 of "Data" holds a percentage, a
 * currency amount and a date, each with a number format; A1:B1 is merged;
 * column A is 125 px wide; there are `rows` data rows under the header.
 */
export function sampleWorkbook(rows = 25): WorkBook {
  const aoa: (string | number | boolean)[][] = [["Name", "Pct", "Amt", "Date"]];
  for (let i = 0; i < rows; i += 1) {
    aoa.push([`r${i}`, 0.153, 1234.5, 45000 + i]);
  }
  aoa.push(["flag", true]);
  const data = utils.aoa_to_sheet(aoa, { dense: true });
  const cells = data["!data"] as CellObject[][];
  cells[1][1].z = "0.0%";
  cells[1][2].z = '"$"#,##0.00';
  cells[1][3].z = "yyyy-mm-dd";
  data["!merges"] = [{ s: { r: 0, c: 0 }, e: { r: 0, c: 1 } }];
  data["!cols"] = [{ wpx: 125 }];
  const book = utils.book_new();
  utils.book_append_sheet(book, data, "Data");
  utils.book_append_sheet(book, utils.aoa_to_sheet([]), "Empty");
  return book;
}

export function workbookBytes(
  book: WorkBook,
  format: FixtureFormat,
  compression = false,
): Uint8Array {
  return new Uint8Array(
    write(book, { type: "array", bookType: BOOK_TYPES[format], compression }),
  );
}

interface CfbLike {
  read: (data: Uint8Array, options: Record<string, string>) => unknown;
  find: (container: unknown, path: string) => { content: Uint8Array } | null;
  utils: {
    cfb_new: () => unknown;
    cfb_add: (container: unknown, path: string, content: Uint8Array) => void;
  };
  write: (container: unknown, options: Record<string, string>) => number[];
}

const cfb = CFB as CfbLike;

/**
 * What an encrypted xlsx looks like from outside: a CFB holding an
 * EncryptionInfo stream and the encrypted package. Enough for SheetJS to
 * report the password; nothing in it decrypts.
 */
export function encryptedXlsxBytes(): Uint8Array {
  const container = cfb.utils.cfb_new();
  cfb.utils.cfb_add(
    container,
    "/EncryptionInfo",
    new Uint8Array([4, 0, 4, 0, 0x40, 0, 0, 0]),
  );
  cfb.utils.cfb_add(container, "/EncryptedPackage", new Uint8Array(64));
  return new Uint8Array(cfb.write(container, { type: "array" }));
}

/** A zip holding the named text entries, stored or deflated. */
export function zipBytes(
  entries: Record<string, string>,
  compression = false,
): Uint8Array {
  const container = cfb.utils.cfb_new();
  const encoder = new TextEncoder();
  for (const [path, text] of Object.entries(entries)) {
    cfb.utils.cfb_add(container, path, encoder.encode(text));
  }
  return new Uint8Array(
    cfb.write(container, {
      type: "array",
      fileType: "zip",
      ...(compression ? { compression: "true" } : {}),
    }),
  );
}

/**
 * A copy of a zip whose central directory claims every entry unpacks to
 * `bytes`, as a zip bomb's would. The data itself is unchanged.
 */
export function withDeclaredSize(zip: Uint8Array, bytes: number): Uint8Array {
  const copy = zip.slice();
  const view = new DataView(copy.buffer);
  for (let at = 0; at + 46 <= copy.byteLength; at += 1) {
    if (view.getUint32(at, true) === 0x02014b50) {
      view.setUint32(at + 24, bytes, true);
    }
  }
  return copy;
}

/**
 * A copy of a zip-based workbook with one entry's text rewritten, for files
 * SheetJS would refuse to write: a crafted range, a merge past the sheet.
 */
export function withEntryText(
  zip: Uint8Array,
  path: string,
  rewrite: (text: string) => string,
): Uint8Array {
  const container = cfb.read(zip, { type: "array" });
  // CFB names zip entries from a root, so a path needs its leading slash.
  const entry = cfb.find(container, `/${path}`);
  if (!entry) {
    throw new Error(`no ${path} in the zip`);
  }
  entry.content = new TextEncoder().encode(
    rewrite(new TextDecoder().decode(entry.content)),
  );
  return new Uint8Array(
    cfb.write(container, { type: "array", fileType: "zip" }),
  );
}
