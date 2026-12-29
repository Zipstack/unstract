/*
 * Just enough of the zip format to judge a file before SheetJS unpacks it.
 * The directory is found and read exactly as SheetJS reads it, so both see
 * the same entries. Declared sizes are only a first check: a file can
 * declare anything, so each entry is then inflated, the way SheetJS will
 * inflate it, and the real bytes are counted.
 */

const EOCD_SIGNATURE = 0x06054b50;
const CENTRAL_SIGNATURE = 0x02014b50;
const LOCAL_SIGNATURE = 0x04034b50;
const EOCD_SIZE = 22;
const MAX_COMMENT = 0xffff;
/** A field at its maximum means the real value is in a zip64 record. */
const ZIP64_U16 = 0xffff;
const ZIP64_U32 = 0xffffffff;
/** The extra-field record that carries 64-bit sizes. */
const ZIP64_EXTRA_ID = 0x0001;
const LOCAL_HEADER_SIZE = 30;

export interface ZipEntry {
  /** As SheetJS names it: the local header's bytes, one character each. */
  readonly name: string;
  /** From the local header, which is the one SheetJS follows. */
  readonly method: number;
  /** Where the entry's data starts, past its local header. */
  readonly dataStart: number;
  /** The central directory's size, which bounds a deflated entry's data. */
  readonly compressedSize: number;
  /** The size SheetJS copies when the entry is stored. */
  readonly storedSize: number;
  /** The largest uncompressed size either header declares. */
  readonly uncompressedSize: number;
}

export interface ZipDirectory {
  readonly entries: readonly ZipEntry[];
  /** The sum of every entry's declared uncompressed size, the largest its headers give. */
  readonly unpackedBytes: number;
}

/** Why a zip could not be judged. */
export type ZipProblem = "malformed" | "zip64";

export class ZipError extends Error {
  readonly problem: ZipProblem;

  constructor(problem: ZipProblem) {
    super(`zip: ${problem}`);
    this.name = "ZipError";
    this.problem = problem;
  }
}

interface Sizes {
  readonly compressed: number;
  readonly uncompressed: number;
}

/**
 * The sizes a zip64 extra-field record declares, or null when the field has
 * none. SheetJS reads both whatever the header's own sizes say, and uses
 * each that is not 0.
 */
function zip64ExtraSizes(
  view: DataView,
  start: number,
  length: number,
): Sizes | null {
  const stop = start + length;
  let at = start;
  while (at + 4 <= stop) {
    const size = view.getUint16(at + 2, true);
    if (view.getUint16(at, true) === ZIP64_EXTRA_ID) {
      if (size < 16 || at + 20 > stop) {
        throw new ZipError("malformed");
      }
      const u64 = (field: number) =>
        view.getUint32(field + 4, true) * 2 ** 32 + view.getUint32(field, true);
      return { uncompressed: u64(at + 4), compressed: u64(at + 12) };
    }
    at += 4 + size;
  }
  return null;
}

/** A header's own sizes, replaced by its zip64 record's where those are set. */
function sizesOf(own: Sizes, zip64: Sizes | null): Sizes {
  return {
    compressed: zip64?.compressed || own.compressed,
    uncompressed: zip64?.uncompressed || own.uncompressed,
  };
}

interface LocalHeader {
  readonly method: number;
  readonly dataStart: number;
  readonly name: Uint8Array;
  readonly sizes: Sizes;
  /** Whether the header has an extra field, which lets the central zip64 record override it. */
  readonly hasExtra: boolean;
}

function readLocalHeader(view: DataView, at: number): LocalHeader {
  if (
    at + LOCAL_HEADER_SIZE > view.byteLength ||
    view.getUint32(at, true) !== LOCAL_SIGNATURE
  ) {
    throw new ZipError("malformed");
  }
  const nameLength = view.getUint16(at + 26, true);
  const extraLength = view.getUint16(at + 28, true);
  const extraStart = at + LOCAL_HEADER_SIZE + nameLength;
  const dataStart = extraStart + extraLength;
  if (dataStart > view.byteLength) {
    throw new ZipError("malformed");
  }
  const start = view.byteOffset + at + LOCAL_HEADER_SIZE;
  return {
    method: view.getUint16(at + 8, true),
    dataStart,
    name: new Uint8Array(view.buffer, start, nameLength),
    hasExtra: extraLength > 0,
    sizes: sizesOf(
      {
        compressed: view.getUint32(at + 18, true),
        uncompressed: view.getUint32(at + 22, true),
      },
      zip64ExtraSizes(view, extraStart, extraLength),
    ),
  };
}

/**
 * The end record SheetJS uses: the last signature in the file, searched from
 * four bytes before the end. One too close to the end to hold a whole record
 * would give SheetJS a different directory, so it is refused.
 */
function findEndRecord(view: DataView): number {
  const lowest = Math.max(0, view.byteLength - EOCD_SIZE - MAX_COMMENT);
  for (let at = view.byteLength - 4; at >= lowest; at -= 1) {
    if (view.getUint32(at, true) === EOCD_SIGNATURE) {
      if (at + EOCD_SIZE > view.byteLength) {
        throw new ZipError("malformed");
      }
      return at;
    }
  }
  throw new ZipError("malformed");
}

/**
 * Whether SheetJS, looking for `file` in a zip, may take the entry `name`
 * (`safegetzipfile`, over the paths `parse_zip` gives entries): the case is
 * ignored, a leading slash dropped, and either slash matches.
 */
export function sheetjsMayFind(name: string, file: string): boolean {
  const root = "Root Entry/";
  const path = name.startsWith(root)
    ? name
    : `${root}${name}`.replace("//", "/");
  const found = path.replace(/^Root Entry[/]/, "").toLowerCase();
  const backslashed = file.toLowerCase().replace(/[/]/g, "\\");
  return found === backslashed || found === backslashed.replace(/\\/g, "/");
}

function sameBytes(a: Uint8Array, b: Uint8Array): boolean {
  return a.length === b.length && a.every((byte, index) => byte === b[index]);
}

/**
 * Reads the central directory. Zip64 archives are refused rather than read:
 * no spreadsheet under the 30 MB file cap needs one, so one here is a file
 * built to confuse the check.
 */
export function readZipDirectory(bytes: Uint8Array): ZipDirectory {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (view.byteLength < EOCD_SIZE) {
    throw new ZipError("malformed");
  }
  const end = findEndRecord(view);
  // SheetJS counts the entries on this disk; the total must agree.
  const count = view.getUint16(end + 8, true);
  if (count !== view.getUint16(end + 10, true)) {
    throw new ZipError("malformed");
  }
  const size = view.getUint32(end + 12, true);
  const offset = view.getUint32(end + 16, true);
  if (count === ZIP64_U16 || size === ZIP64_U32 || offset === ZIP64_U32) {
    throw new ZipError("zip64");
  }
  if (offset + size > end) {
    throw new ZipError("malformed");
  }

  const entries: ZipEntry[] = [];
  let unpackedBytes = 0;
  let at = offset;
  for (let index = 0; index < count; index += 1) {
    if (at + 46 > end || view.getUint32(at, true) !== CENTRAL_SIGNATURE) {
      throw new ZipError("malformed");
    }
    const ownCompressed = view.getUint32(at + 20, true);
    const ownUncompressed = view.getUint32(at + 24, true);
    const nameLength = view.getUint16(at + 28, true);
    const extraLength = view.getUint16(at + 30, true);
    const commentLength = view.getUint16(at + 32, true);
    const localOffset = view.getUint32(at + 42, true);
    if (
      ownCompressed === ZIP64_U32 ||
      ownUncompressed === ZIP64_U32 ||
      localOffset === ZIP64_U32
    ) {
      throw new ZipError("zip64");
    }
    const nameStart = at + 46;
    const next = nameStart + nameLength + extraLength + commentLength;
    if (next > end) {
      throw new ZipError("malformed");
    }
    const centralZip64 = zip64ExtraSizes(
      view,
      nameStart + nameLength,
      extraLength,
    );
    const central = sizesOf(
      { compressed: ownCompressed, uncompressed: ownUncompressed },
      centralZip64,
    );
    const local = readLocalHeader(view, localOffset);
    // SheetJS names the entry from its local header, so one whose central
    // name differs would escape every check made by name.
    const name = bytes.subarray(nameStart, nameStart + nameLength);
    if (!sameBytes(name, local.name)) {
      throw new ZipError("malformed");
    }
    const declared = Math.max(central.uncompressed, local.sizes.uncompressed);
    entries.push({
      name: String.fromCharCode(...name),
      method: local.method,
      dataStart: local.dataStart,
      compressedSize: central.compressed,
      // parse_local_file: a central zip64 size replaces the local one only
      // when the local header has an extra field of its own.
      storedSize:
        (local.hasExtra && centralZip64?.compressed) || local.sizes.compressed,
      uncompressedSize: declared,
    });
    unpackedBytes += declared;
    at = next;
  }
  return { entries, unpackedBytes };
}

/**
 * Inflates deflated data, handing each piece to `take`. The data must hold
 * exactly one whole stream: SheetJS inflates from the entry's start until
 * its stream ends, whatever the headers say, so a stream that runs past the
 * data is refused rather than counted short.
 */
async function inflateRaw(
  data: Uint8Array,
  take: (chunk: Uint8Array) => void,
): Promise<void> {
  const reader = new Blob([data.slice()])
    .stream()
    .pipeThrough(new DecompressionStream("deflate-raw"))
    .getReader();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        return;
      }
      take(value);
    }
  } catch (error) {
    if (error instanceof ZipError) {
      await reader.cancel().catch(() => undefined);
      throw error;
    }
    throw new ZipError("malformed");
  }
}

function dataOf(bytes: Uint8Array, entry: ZipEntry): Uint8Array {
  const size = entry.method === 0 ? entry.storedSize : entry.compressedSize;
  if (entry.dataStart + size > bytes.byteLength) {
    throw new ZipError("malformed");
  }
  return bytes.subarray(entry.dataStart, entry.dataStart + size);
}

/**
 * One entry's contents, stored or deflated, refusing to inflate past `limit`
 * bytes whatever the entry declares.
 */
export async function readZipEntry(
  bytes: Uint8Array,
  entry: ZipEntry,
  limit: number,
): Promise<Uint8Array> {
  const data = dataOf(bytes, entry);
  if (entry.method === 0) {
    if (data.byteLength > limit) {
      throw new ZipError("malformed");
    }
    return data;
  }
  if (entry.method !== 8) {
    throw new ZipError("malformed");
  }
  const chunks: Uint8Array[] = [];
  let length = 0;
  await inflateRaw(data, (chunk) => {
    length += chunk.byteLength;
    if (length > limit) {
      throw new ZipError("malformed");
    }
    chunks.push(chunk);
  });
  const out = new Uint8Array(length);
  let at = 0;
  for (const chunk of chunks) {
    out.set(chunk, at);
    at += chunk.byteLength;
  }
  return out;
}

/**
 * The bytes every entry really unpacks to, inflated one at a time and kept
 * by none. Stops once past `limit` and returns what it counted so far.
 */
export async function measureUnpacked(
  bytes: Uint8Array,
  directory: ZipDirectory,
  limit: number,
): Promise<number> {
  let total = 0;
  for (const entry of directory.entries) {
    const data = dataOf(bytes, entry);
    if (entry.method === 0) {
      total += data.byteLength;
    } else if (entry.method === 8) {
      try {
        await inflateRaw(data, (chunk) => {
          total += chunk.byteLength;
          if (total > limit) {
            throw new ZipError("malformed");
          }
        });
      } catch (error) {
        if (total > limit) {
          return total;
        }
        throw error;
      }
    } else {
      throw new ZipError("malformed");
    }
    if (total > limit) {
      return total;
    }
  }
  return total;
}
