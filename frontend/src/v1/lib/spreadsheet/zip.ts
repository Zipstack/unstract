/*
 * Just enough of the zip format to judge a file before SheetJS unpacks it:
 * the sizes its entries declare, and one small entry's text. SheetJS
 * allocates each entry's buffer from the size its local header declares, so
 * both headers are read and the larger size counts. A file that understates
 * them is caught by the worker's timeout.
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
  readonly name: string;
  readonly method: number;
  readonly compressedSize: number;
  readonly uncompressedSize: number;
  readonly localOffset: number;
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

/**
 * The uncompressed size a zip64 extra-field record declares, or 0 when the
 * field has none. SheetJS reads it whatever the header's own size says.
 */
function zip64ExtraSize(view: DataView, start: number, length: number): number {
  const stop = start + length;
  let at = start;
  while (at + 4 <= stop) {
    const size = view.getUint16(at + 2, true);
    if (view.getUint16(at, true) === ZIP64_EXTRA_ID) {
      if (size < 8 || at + 12 > stop) {
        throw new ZipError("malformed");
      }
      return (
        view.getUint32(at + 8, true) * 2 ** 32 + view.getUint32(at + 4, true)
      );
    }
    at += 4 + size;
  }
  return 0;
}

/** The uncompressed size a local header declares, in its own field or a zip64 record. */
function localUncompressedSize(view: DataView, at: number): number {
  if (
    at + LOCAL_HEADER_SIZE > view.byteLength ||
    view.getUint32(at, true) !== LOCAL_SIGNATURE
  ) {
    throw new ZipError("malformed");
  }
  const nameLength = view.getUint16(at + 26, true);
  const extraLength = view.getUint16(at + 28, true);
  const extraStart = at + LOCAL_HEADER_SIZE + nameLength;
  if (extraStart + extraLength > view.byteLength) {
    throw new ZipError("malformed");
  }
  return Math.max(
    view.getUint32(at + 22, true),
    zip64ExtraSize(view, extraStart, extraLength),
  );
}

function findEndRecord(view: DataView): number {
  const lowest = Math.max(0, view.byteLength - EOCD_SIZE - MAX_COMMENT);
  for (let at = view.byteLength - EOCD_SIZE; at >= lowest; at -= 1) {
    if (view.getUint32(at, true) === EOCD_SIGNATURE) {
      return at;
    }
  }
  throw new ZipError("malformed");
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
  const count = view.getUint16(end + 10, true);
  const size = view.getUint32(end + 12, true);
  const offset = view.getUint32(end + 16, true);
  if (count === ZIP64_U16 || size === ZIP64_U32 || offset === ZIP64_U32) {
    throw new ZipError("zip64");
  }
  if (offset + size > end) {
    throw new ZipError("malformed");
  }

  const decoder = new TextDecoder();
  const entries: ZipEntry[] = [];
  let unpackedBytes = 0;
  let at = offset;
  for (let index = 0; index < count; index += 1) {
    if (at + 46 > end || view.getUint32(at, true) !== CENTRAL_SIGNATURE) {
      throw new ZipError("malformed");
    }
    const compressedSize = view.getUint32(at + 20, true);
    const uncompressedSize = view.getUint32(at + 24, true);
    const nameLength = view.getUint16(at + 28, true);
    const extraLength = view.getUint16(at + 30, true);
    const commentLength = view.getUint16(at + 32, true);
    const localOffset = view.getUint32(at + 42, true);
    if (
      compressedSize === ZIP64_U32 ||
      uncompressedSize === ZIP64_U32 ||
      localOffset === ZIP64_U32
    ) {
      throw new ZipError("zip64");
    }
    const nameStart = at + 46;
    const next = nameStart + nameLength + extraLength + commentLength;
    if (next > end) {
      throw new ZipError("malformed");
    }
    const declared = Math.max(
      uncompressedSize,
      zip64ExtraSize(view, nameStart + nameLength, extraLength),
      localUncompressedSize(view, localOffset),
    );
    entries.push({
      name: decoder.decode(bytes.subarray(nameStart, nameStart + nameLength)),
      method: view.getUint16(at + 10, true),
      compressedSize,
      uncompressedSize: declared,
      localOffset,
    });
    unpackedBytes += declared;
    at = next;
  }
  return { entries, unpackedBytes };
}

async function inflateRaw(
  data: Uint8Array,
  limit: number,
): Promise<Uint8Array> {
  const stream = new Blob([data.slice()])
    .stream()
    .pipeThrough(new DecompressionStream("deflate-raw"));
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let length = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    length += value.byteLength;
    if (length > limit) {
      await reader.cancel();
      throw new ZipError("malformed");
    }
    chunks.push(value);
  }
  const out = new Uint8Array(length);
  let at = 0;
  for (const chunk of chunks) {
    out.set(chunk, at);
    at += chunk.byteLength;
  }
  return out;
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
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const at = entry.localOffset;
  if (
    at + LOCAL_HEADER_SIZE > view.byteLength ||
    view.getUint32(at, true) !== LOCAL_SIGNATURE
  ) {
    throw new ZipError("malformed");
  }
  const start =
    at +
    LOCAL_HEADER_SIZE +
    view.getUint16(at + 26, true) +
    view.getUint16(at + 28, true);
  const stop = start + entry.compressedSize;
  if (stop > view.byteLength) {
    throw new ZipError("malformed");
  }
  const data = bytes.subarray(start, stop);
  if (entry.method === 0) {
    if (data.byteLength > limit) {
      throw new ZipError("malformed");
    }
    return data;
  }
  if (entry.method === 8) {
    return inflateRaw(data, limit);
  }
  throw new ZipError("malformed");
}
