/*
 * Checks run on a file's bytes before SheetJS sees them. SheetJS reads almost
 * anything: given bytes it does not recognise it falls back to parsing them
 * as plain text, so a renamed file would show as a sheet of garbage. Each
 * format must start with its own signature, and a zip must not unpack to
 * more than MAX_UNPACKED_BYTES, counted by inflating it. SheetJS picks a
 * zip's reader by the files inside it, not by its name, so a zip must also
 * hold the files of its declared format. Markup that makes SheetJS build far
 * more than the file's bytes is refused too (odsCells, ooxml).
 */
import { MAX_MANIFEST_BYTES, MAX_UNPACKED_BYTES } from "./limits";
import { exceeds, odsExpansion, odsText } from "./odsCells";
import { ooxmlRefusal } from "./ooxml";
import type { SpreadsheetFailure, SpreadsheetFormat } from "./types";
import {
  measureUnpacked,
  readZipDirectory,
  readZipEntry,
  sheetjsMayFind,
  type ZipDirectory,
  type ZipEntry,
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

/** Whether SheetJS reads these bytes with its OpenDocument reader. */
export function readsAsOds(bytes: Uint8Array): boolean {
  if (containerOf(bytes) !== "zip") {
    return false;
  }
  try {
    return zipReader(readZipDirectory(bytes)) === "ods";
  } catch (error) {
    if (error instanceof ZipError) {
      return false;
    }
    throw error;
  }
}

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

/**
 * The reader SheetJS's `parse_zip` picks for a zip, by the files it looks
 * for, in its order: OpenDocument (also for a UOF `objectdata.xml`),
 * Numbers, then Office Open XML. Anything else it reads as a zip nested in
 * `Index.zip`, or refuses.
 */
export function zipReader(directory: ZipDirectory): "ods" | "ooxml" | "other" {
  const has = (file: string) =>
    directory.entries.some((entry) => sheetjsMayFind(entry.name, file));
  if (has(ODS_MANIFEST) || has("objectdata.xml")) {
    return "ods";
  }
  if (has("Index/Document.iwa")) {
    return "other";
  }
  return has("[Content_Types].xml") ? "ooxml" : "other";
}

const ZIP_READER: Record<SpreadsheetFormat, "ods" | "ooxml" | null> = {
  xlsx: "ooxml",
  xlsm: "ooxml",
  xls: null,
  ods: "ods",
};

/** Every entry SheetJS may take when it looks for `file`. */
function entriesFor(directory: ZipDirectory, file: string): ZipEntry[] {
  return directory.entries.filter((entry) => sheetjsMayFind(entry.name, file));
}

async function odsRefusal(
  bytes: Uint8Array,
  directory: ZipDirectory,
): Promise<SpreadsheetFailure | null> {
  // An encrypted ods keeps a plain manifest that says so; its encrypted
  // content.xml only gives SheetJS a confusing "bad compressed size".
  for (const manifest of entriesFor(directory, ODS_MANIFEST)) {
    const text = new TextDecoder().decode(
      await readZipEntry(bytes, manifest, MAX_MANIFEST_BYTES),
    );
    if (text.includes("encryption-data")) {
      return { kind: "encrypted" };
    }
  }
  for (const content of entriesFor(directory, ODS_CONTENT)) {
    const xml = odsText(await readZipEntry(bytes, content, MAX_UNPACKED_BYTES));
    if (exceeds(odsExpansion(xml))) {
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
    const reader = zipReader(directory);
    if (reader !== ZIP_READER[format]) {
      return { kind: "unsupported" };
    }
    if (reader === "ods") {
      return await odsRefusal(bytes, directory);
    }
    if (reader === "ooxml") {
      return await ooxmlRefusal(bytes, directory, MAX_UNPACKED_BYTES);
    }
  } catch (error) {
    if (error instanceof ZipError) {
      return { kind: "unsupported" };
    }
    throw error;
  }
  return null;
}
