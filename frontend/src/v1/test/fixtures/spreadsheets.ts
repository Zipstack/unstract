/* Spreadsheet fixtures built in memory with SheetJS. */
import { deflateRawSync } from "node:zlib";
import { type CellObject, CFB, utils, type WorkBook, write } from "xlsx";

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

export interface CraftedZip {
  /** What the entry holds, unpacked. */
  content?: Uint8Array;
  deflate?: boolean;
  /** The headers' uncompressed sizes; each defaults to the real size. */
  localSize?: number;
  centralSize?: number;
  /** The central directory's compressed size; defaults to the real one. */
  centralCompressed?: number;
  /** Uncompressed sizes for a zip64 extra-field record in each header. */
  localZip64?: number;
  centralZip64?: number;
  /** A compressed size for the central header's zip64 record. */
  centralZip64Compressed?: number;
  /** The entry's name in each header; the local one defaults to the central. */
  name?: string;
  localName?: string;
  /** Bytes of a zip64 record, if not the standard 16. */
  zip64Length?: number;
  /** Puts a timestamp record ahead of the zip64 one. */
  timestampFirst?: boolean;
  /** The end record's "entries on this disk", if not 1. */
  diskEntries?: number;
  /** Bytes after the end record. */
  trailer?: Uint8Array;
}

/**
 * A one-entry zip built by hand, so each header can lie on its own about
 * the entry's sizes, as a crafted file would.
 */
export function craftedZip({
  content = new TextEncoder().encode("hello"),
  deflate = false,
  localSize = content.length,
  centralSize = content.length,
  centralCompressed,
  localZip64,
  centralZip64,
  centralZip64Compressed,
  name: centralName = "a.txt",
  localName = centralName,
  zip64Length = 16,
  timestampFirst = false,
  diskEntries = 1,
  trailer = new Uint8Array(0),
}: CraftedZip = {}): Uint8Array {
  const name = new TextEncoder().encode(centralName);
  const ownName = new TextEncoder().encode(localName);
  const data = deflate
    ? new Uint8Array(deflateRawSync(content))
    : content.slice();
  const extra = (size: number | undefined, compressed?: number) => {
    if (size === undefined && compressed === undefined) {
      return new Uint8Array(0);
    }
    const stamp = timestampFirst ? 9 : 0;
    const field = new Uint8Array(stamp + 4 + zip64Length);
    const view = new DataView(field.buffer);
    if (timestampFirst) {
      view.setUint16(0, 0x5455, true);
      view.setUint16(2, 5, true);
    }
    view.setUint16(stamp, 0x0001, true);
    view.setUint16(stamp + 2, zip64Length, true);
    const u64 = (at: number, value: number) => {
      view.setUint32(at, value % 2 ** 32, true);
      view.setUint32(at + 4, Math.floor(value / 2 ** 32), true);
    };
    if (zip64Length >= 8 && size !== undefined) {
      u64(stamp + 4, size);
    }
    if (zip64Length >= 16 && compressed !== undefined) {
      u64(stamp + 12, compressed);
    }
    return field;
  };
  const method = deflate ? 8 : 0;
  const localExtra = extra(localZip64);
  const centralExtra = extra(centralZip64, centralZip64Compressed);
  const local = new Uint8Array(30 + ownName.length + localExtra.length);
  const lv = new DataView(local.buffer);
  lv.setUint32(0, 0x04034b50, true);
  lv.setUint16(8, method, true);
  lv.setUint32(18, data.length, true);
  lv.setUint32(22, localSize, true);
  lv.setUint16(26, ownName.length, true);
  lv.setUint16(28, localExtra.length, true);
  local.set(ownName, 30);
  local.set(localExtra, 30 + ownName.length);
  const central = new Uint8Array(46 + name.length + centralExtra.length);
  const cv = new DataView(central.buffer);
  cv.setUint32(0, 0x02014b50, true);
  cv.setUint16(10, method, true);
  cv.setUint32(20, centralCompressed ?? data.length, true);
  cv.setUint32(24, centralSize, true);
  cv.setUint16(28, name.length, true);
  cv.setUint16(30, centralExtra.length, true);
  central.set(name, 46);
  central.set(centralExtra, 46 + name.length);
  const end = new Uint8Array(22);
  const ev = new DataView(end.buffer);
  const centralOffset = local.length + data.length;
  ev.setUint32(0, 0x06054b50, true);
  ev.setUint16(8, diskEntries, true);
  ev.setUint16(10, 1, true);
  ev.setUint32(12, central.length, true);
  ev.setUint32(16, centralOffset, true);
  const zip = new Uint8Array(
    centralOffset + central.length + end.length + trailer.length,
  );
  zip.set(local, 0);
  zip.set(data, local.length);
  zip.set(central, centralOffset);
  zip.set(end, centralOffset + central.length);
  zip.set(trailer, centralOffset + central.length + end.length);
  return zip;
}

/**
 * An Excel 95 xls in code page 1251 whose one cell reads "Привет". SheetJS
 * cannot write that code page, so a Latin file is written and patched: its
 * CODEPAGE record and the cell's six bytes.
 */
export function cyrillicBiff5(): Uint8Array {
  const book = utils.book_new();
  utils.book_append_sheet(book, utils.aoa_to_sheet([["QWERTY"]]), "S");
  const bytes = new Uint8Array(
    write(book, { bookType: "biff5", type: "array" }),
  );
  const find = (sequence: readonly number[]) =>
    bytes.findIndex((_, at) =>
      sequence.every((byte, offset) => bytes[at + offset] === byte),
    );
  const codePage = find([0x42, 0x00, 0x02, 0x00]);
  bytes.set([0xe3, 0x04], codePage + 4);
  bytes.set(
    [0xcf, 0xf0, 0xe8, 0xe2, 0xe5, 0xf2],
    find([...new TextEncoder().encode("QWERTY")]),
  );
  return bytes;
}

const ODS_MIME = "application/vnd.oasis.opendocument.spreadsheet";

/** An ods holding `content` as its content.xml. */
export function odsWithContent(content: string | Uint8Array): Uint8Array {
  const container = cfb.utils.cfb_new();
  const encoder = new TextEncoder();
  const bytes = (text: string | Uint8Array) =>
    typeof text === "string" ? encoder.encode(text) : text;
  cfb.utils.cfb_add(container, "mimetype", bytes(ODS_MIME));
  cfb.utils.cfb_add(
    container,
    "META-INF/manifest.xml",
    bytes("<manifest:manifest/>"),
  );
  cfb.utils.cfb_add(
    container,
    "styles.xml",
    bytes("<office:document-styles/>"),
  );
  cfb.utils.cfb_add(container, "content.xml", bytes(content));
  return new Uint8Array(
    cfb.write(container, { type: "array", fileType: "zip" }),
  );
}

/** content.xml around one sheet's table markup. */
export function odsDocument(table: string): string {
  return `<office:document-content><office:body><office:spreadsheet>${table}</office:spreadsheet></office:body></office:document-content>`;
}

/**
 * The table LibreOffice 24.2 writes for the CSV rows `1,1,1` and `2,2,2`:
 * each row is one cell repeated across three columns.
 */
export const LIBREOFFICE_REPEATED_TABLE =
  '<table:table table:name="repeated" table:style-name="ta1"><table:table-column table:style-name="co1" table:number-columns-repeated="3" table:default-cell-style-name="Default"/><table:table-row table:style-name="ro1"><table:table-cell table:number-columns-repeated="3" office:value-type="float" office:value="1" calcext:value-type="float"><text:p>1</text:p></table:table-cell></table:table-row><table:table-row table:style-name="ro1"><table:table-cell table:number-columns-repeated="3" office:value-type="float" office:value="2" calcext:value-type="float"><text:p>2</text:p></table:table-cell></table:table-row></table:table>';

export interface StoredEntry {
  readonly name: string;
  readonly data: Uint8Array;
  /** The name in the local header, if not `name`. */
  readonly localName?: string;
  /** The local header's sizes, if not the data's. */
  readonly localSize?: number;
  /** A zip64 record in the central header giving this compressed size. */
  readonly centralZip64Compressed?: number;
}

/**
 * A zip of stored entries built by hand, so each entry's headers can
 * disagree as a crafted file's would. An entry with a central zip64 record
 * also gets an empty extra field in its local header.
 */
export function storedZip(entries: readonly StoredEntry[]): Uint8Array {
  const encoder = new TextEncoder();
  const locals: Uint8Array[] = [];
  const centrals: Uint8Array[] = [];
  let offset = 0;
  for (const entry of entries) {
    const name = encoder.encode(entry.name);
    const localName = encoder.encode(entry.localName ?? entry.name);
    const size = entry.localSize ?? entry.data.length;
    const zip64 = entry.centralZip64Compressed;
    const localExtra = zip64 === undefined ? 0 : 4;
    const local = new Uint8Array(30 + localName.length + localExtra);
    const lv = new DataView(local.buffer);
    lv.setUint32(0, 0x04034b50, true);
    lv.setUint32(18, size, true);
    lv.setUint32(22, size, true);
    lv.setUint16(26, localName.length, true);
    lv.setUint16(28, localExtra, true);
    local.set(localName, 30);
    if (localExtra) {
      // An unknown record of no length: present, but declaring nothing.
      lv.setUint16(30 + localName.length, 0x7a7a, true);
    }
    const centralExtra = zip64 === undefined ? 0 : 20;
    const central = new Uint8Array(46 + name.length + centralExtra);
    const cv = new DataView(central.buffer);
    cv.setUint32(0, 0x02014b50, true);
    cv.setUint32(20, size, true);
    cv.setUint32(24, size, true);
    cv.setUint16(28, name.length, true);
    cv.setUint16(30, centralExtra, true);
    cv.setUint32(42, offset, true);
    central.set(name, 46);
    if (zip64 !== undefined) {
      const at = 46 + name.length;
      cv.setUint16(at, 0x0001, true);
      cv.setUint16(at + 2, 16, true);
      cv.setUint32(at + 4, size, true);
      cv.setUint32(at + 12, zip64 % 2 ** 32, true);
      cv.setUint32(at + 16, Math.floor(zip64 / 2 ** 32), true);
    }
    locals.push(local, entry.data);
    centrals.push(central);
    offset += local.length + entry.data.length;
  }
  const centralSize = centrals.reduce((sum, part) => sum + part.length, 0);
  const end = new Uint8Array(22);
  const ev = new DataView(end.buffer);
  ev.setUint32(0, 0x06054b50, true);
  ev.setUint16(8, entries.length, true);
  ev.setUint16(10, entries.length, true);
  ev.setUint32(12, centralSize, true);
  ev.setUint32(16, offset, true);
  const zip = new Uint8Array(offset + centralSize + end.length);
  let at = 0;
  for (const part of [...locals, ...centrals, end]) {
    zip.set(part, at);
    at += part.length;
  }
  return zip;
}
