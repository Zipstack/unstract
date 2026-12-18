/*
 * Checks run on a file's bytes before SheetJS sees them. SheetJS reads almost
 * anything: given bytes it does not recognise it falls back to parsing them
 * as plain text, so a renamed file would show as a sheet of garbage. Each
 * format must start with its own signature, and a zip must not declare more
 * than MAX_UNPACKED_BYTES unpacked.
 */
import { MAX_MANIFEST_BYTES, MAX_UNPACKED_BYTES } from "./limits";
import type { SpreadsheetFailure, SpreadsheetFormat } from "./types";
import { readZipDirectory, readZipEntry, ZipError } from "./zip";

const ZIP = [0x50, 0x4b, 0x03, 0x04];
/** Compound File Binary: xls, and the container of an encrypted xlsx. */
const CFB = [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1];
/** The first record of a BIFF2, BIFF3 or BIFF4 xls, which is not in a CFB. */
const BIFF_BOF_HIGH_BYTES = new Set([0x00, 0x02, 0x04]);
const ODS_MANIFEST = "META-INF/manifest.xml";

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
    if (directory.unpackedBytes > MAX_UNPACKED_BYTES) {
      return { kind: "too-large", limit: "unpacked" };
    }
    if (format === "ods") {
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
    }
  } catch (error) {
    if (error instanceof ZipError) {
      return { kind: "unsupported" };
    }
    throw error;
  }
  return null;
}
