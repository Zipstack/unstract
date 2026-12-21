/*
 * Checks run on a file's bytes before SheetJS sees them. SheetJS reads almost
 * anything: given bytes it does not recognise it falls back to parsing them
 * as plain text, so a renamed file would show as a sheet of garbage. Each
 * format must start with its own signature, and a zip must not unpack to
 * more than MAX_UNPACKED_BYTES, counted by inflating it.
 */
import {
  MAX_LOAD_ALL_ROWS,
  MAX_MANIFEST_BYTES,
  MAX_REPEATED_CELLS,
  MAX_UNPACKED_BYTES,
} from "./limits";
import type { SpreadsheetFailure, SpreadsheetFormat } from "./types";
import {
  measureUnpacked,
  readZipDirectory,
  readZipEntry,
  type ZipDirectory,
  ZipError,
} from "./zip";

const ZIP = [0x50, 0x4b, 0x03, 0x04];
/** Compound File Binary: xls, and the container of an encrypted xlsx. */
const CFB = [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1];
/** The first record of a BIFF2, BIFF3 or BIFF4 xls, which is not in a CFB. */
const BIFF_BOF_HIGH_BYTES = new Set([0x00, 0x02, 0x04]);
const ODS_MANIFEST = "META-INF/manifest.xml";
const ODS_CONTENT = "content.xml";

export type Container = "zip" | "cfb" | "biff";

function startsWith(bytes: Uint8Array, signature: readonly number[]): boolean {
  return (
    bytes.byteLength >= signature.length &&
    signature.every((byte, index) => bytes[index] === byte)
  );
}

export function containerOf(bytes: Uint8Array): Container | null {
  if (startsWith(bytes, ZIP)) {
    return "zip";
  }
  if (startsWith(bytes, CFB)) {
    return "cfb";
  }
  if (
    bytes.byteLength >= 2 &&
    bytes[0] === 0x09 &&
    BIFF_BOF_HIGH_BYTES.has(bytes[1])
  ) {
    return "biff";
  }
  return null;
}

/**
 * The containers each format may arrive in. An encrypted xlsx or xlsm is a
 * CFB holding the encrypted package, so CFB is allowed there and SheetJS
 * reports the password.
 */
const ALLOWED: Record<SpreadsheetFormat, ReadonlySet<Container>> = {
  xlsx: new Set(["zip", "cfb"]),
  xlsm: new Set(["zip", "cfb"]),
  xls: new Set(["cfb", "biff"]),
  ods: new Set(["zip"]),
};

const ODS_TAG =
  /<(\/?)(?:[\w.-]+:)?(table-row|table-cell|table|p)(?=[\s/>])([^>]*?)(\/?)>/g;

function repeat(attributes: string, name: string): number {
  const match = new RegExp(`${name}="(\\d+)"`).exec(attributes);
  return match ? Number(match[1]) || 1 : 1;
}

/**
 * Cells an ods's repeat attributes add beyond those written out, as SheetJS
 * expands them: a cell with text, repeated across columns, in a row repeated
 * down the sheet. SheetJS does this before its row limit applies, so a few
 * bytes can ask for millions of cells. Empty padding, as LibreOffice writes
 * to the edge of every sheet, makes no cells and is not counted.
 */
export function repeatedCells(xml: string, limit: number): number {
  let extra = 0;
  let row = 0;
  let rowRepeat = 1;
  let cell: { repeat: number; text: boolean } | null = null;
  for (const [, closing, tag, attributes, selfClosing] of xml.matchAll(
    ODS_TAG,
  )) {
    if (tag === "table" && !closing) {
      row = 0;
    } else if (tag === "table-row") {
      if (closing) {
        row += rowRepeat;
        rowRepeat = 1;
      } else {
        rowRepeat = repeat(attributes, "number-rows-repeated");
      }
    } else if (tag === "table-cell") {
      if (!closing && !selfClosing) {
        cell = {
          repeat: repeat(attributes, "number-columns-repeated"),
          text: false,
        };
      } else if (closing && cell) {
        if (cell.text && row < MAX_LOAD_ALL_ROWS) {
          extra += rowRepeat * cell.repeat - 1;
          if (extra > limit) {
            return extra;
          }
        }
        cell = null;
      }
    } else if (tag === "p" && !closing && cell) {
      cell.text = true;
    }
  }
  return extra;
}

async function odsRefusal(
  bytes: Uint8Array,
  directory: ZipDirectory,
): Promise<SpreadsheetFailure | null> {
  // An encrypted ods keeps a plain manifest that says so; its encrypted
  // content.xml only gives SheetJS a confusing "bad compressed size".
  const manifest = directory.entries.find(
    (entry) => entry.name === ODS_MANIFEST,
  );
  if (manifest) {
    const text = new TextDecoder().decode(
      await readZipEntry(bytes, manifest, MAX_MANIFEST_BYTES),
    );
    if (text.includes("encryption-data")) {
      return { kind: "encrypted" };
    }
  }
  const content = directory.entries.find((entry) => entry.name === ODS_CONTENT);
  if (content) {
    const xml = new TextDecoder().decode(
      await readZipEntry(bytes, content, MAX_UNPACKED_BYTES),
    );
    if (repeatedCells(xml, MAX_REPEATED_CELLS) > MAX_REPEATED_CELLS) {
      return { kind: "too-large", limit: "unpacked" };
    }
  }
  return null;
}

/** Null when the bytes may go to SheetJS, else why they may not. */
export async function preflight(
  bytes: Uint8Array,
  format: SpreadsheetFormat,
): Promise<SpreadsheetFailure | null> {
  const container = containerOf(bytes);
  if (container === null || !ALLOWED[format].has(container)) {
    return { kind: "unsupported" };
  }
  if (container !== "zip") {
    return null;
  }
  try {
    const directory = readZipDirectory(bytes);
    if (
      directory.unpackedBytes > MAX_UNPACKED_BYTES ||
      (await measureUnpacked(bytes, directory, MAX_UNPACKED_BYTES)) >
        MAX_UNPACKED_BYTES
    ) {
      return { kind: "too-large", limit: "unpacked" };
    }
    if (format === "ods") {
      return await odsRefusal(bytes, directory);
    }
  } catch (error) {
    if (error instanceof ZipError) {
      return { kind: "unsupported" };
    }
    throw error;
  }
  return null;
}
