import { withDeclaredSize, zipBytes } from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { readZipDirectory, readZipEntry, ZipError } from "./zip";

const ENTRIES = { "a.txt": "hello", "dir/b.xml": "<x>".repeat(500) };

/** A size SheetJS would allocate for, far past MAX_UNPACKED_BYTES. */
const HUGE = 3 * 1024 * 1024 * 1024;

/**
 * A one-entry stored zip, built by hand so each header can lie on its own:
 * `localSize` and `centralSize` go in the headers' size fields, and
 * `localZip64` and `centralZip64`, when given, in a zip64 extra-field record.
 */
function oneEntryZip({
  localSize = 5,
  centralSize = 5,
  localZip64,
  centralZip64,
}: {
  localSize?: number;
  centralSize?: number;
  localZip64?: number;
  centralZip64?: number;
}): Uint8Array {
  const name = new TextEncoder().encode("a.txt");
  const data = new TextEncoder().encode("hello");
  const extra = (size: number | undefined) => {
    if (size === undefined) {
      return new Uint8Array(0);
    }
    const field = new Uint8Array(20);
    const view = new DataView(field.buffer);
    view.setUint16(0, 0x0001, true);
    view.setUint16(2, 16, true);
    view.setUint32(4, size % 2 ** 32, true);
    view.setUint32(8, Math.floor(size / 2 ** 32), true);
    return field;
  };
  const localExtra = extra(localZip64);
  const centralExtra = extra(centralZip64);
  const local = new Uint8Array(30 + name.length + localExtra.length);
  const lv = new DataView(local.buffer);
  lv.setUint32(0, 0x04034b50, true);
  lv.setUint32(18, data.length, true);
  lv.setUint32(22, localSize, true);
  lv.setUint16(26, name.length, true);
  lv.setUint16(28, localExtra.length, true);
  local.set(name, 30);
  local.set(localExtra, 30 + name.length);
  const central = new Uint8Array(46 + name.length + centralExtra.length);
  const cv = new DataView(central.buffer);
  cv.setUint32(0, 0x02014b50, true);
  cv.setUint32(20, data.length, true);
  cv.setUint32(24, centralSize, true);
  cv.setUint16(28, name.length, true);
  cv.setUint16(30, centralExtra.length, true);
  central.set(name, 46);
  central.set(centralExtra, 46 + name.length);
  const end = new Uint8Array(22);
  const ev = new DataView(end.buffer);
  const centralOffset = local.length + data.length;
  ev.setUint32(0, 0x06054b50, true);
  ev.setUint16(8, 1, true);
  ev.setUint16(10, 1, true);
  ev.setUint32(12, central.length, true);
  ev.setUint32(16, centralOffset, true);
  const zip = new Uint8Array(centralOffset + central.length + end.length);
  zip.set(local, 0);
  zip.set(data, local.length);
  zip.set(central, centralOffset);
  zip.set(end, centralOffset + central.length);
  return zip;
}

function problemOf(run: () => unknown): string | null {
  try {
    run();
    return null;
  } catch (error) {
    return error instanceof ZipError ? error.problem : "other";
  }
}

describe("readZipDirectory", () => {
  it("lists every entry with the sizes it declares", () => {
    const { entries, unpackedBytes } = readZipDirectory(zipBytes(ENTRIES));
    const names = entries.map((entry) => entry.name);
    expect(names).toEqual(expect.arrayContaining(["a.txt", "dir/b.xml"]));
    const a = entries.find((entry) => entry.name === "a.txt");
    expect(a?.uncompressedSize).toBe(5);
    expect(unpackedBytes).toBe(
      entries.reduce((sum, entry) => sum + entry.uncompressedSize, 0),
    );
    expect(unpackedBytes).toBeGreaterThanOrEqual(5 + 1500);
  });

  it("reports what the central directory claims, not what the data holds", () => {
    const bomb = withDeclaredSize(zipBytes(ENTRIES), 200 * 1024 * 1024);
    expect(readZipDirectory(bomb).unpackedBytes).toBeGreaterThanOrEqual(
      400 * 1024 * 1024,
    );
  });

  it("counts the size a local header declares, which SheetJS allocates", () => {
    expect(readZipDirectory(oneEntryZip({})).unpackedBytes).toBe(5);
    expect(
      readZipDirectory(oneEntryZip({ localSize: HUGE })).unpackedBytes,
    ).toBe(HUGE);
  });

  it("counts a size a zip64 extra field declares in either header", () => {
    expect(
      readZipDirectory(oneEntryZip({ localZip64: 2 ** 33 })).unpackedBytes,
    ).toBe(2 ** 33);
    expect(
      readZipDirectory(oneEntryZip({ centralZip64: 2 ** 33 })).unpackedBytes,
    ).toBe(2 ** 33);
  });

  it("refuses an entry whose local header is missing", () => {
    const zip = oneEntryZip({});
    zip[0] = 0;
    expect(problemOf(() => readZipDirectory(zip))).toBe("malformed");
  });

  it("refuses bytes with no end record", () => {
    expect(problemOf(() => readZipDirectory(new Uint8Array(10)))).toBe(
      "malformed",
    );
    expect(problemOf(() => readZipDirectory(new Uint8Array(100)))).toBe(
      "malformed",
    );
  });

  it("refuses a zip64 archive", () => {
    const zip = zipBytes(ENTRIES);
    expect(
      problemOf(() => readZipDirectory(withDeclaredSize(zip, 0xffffffff))),
    ).toBe("zip64");
    const view = new DataView(zip.buffer);
    const end = zip.byteLength - 22;
    expect(view.getUint32(end, true)).toBe(0x06054b50);
    const zip64 = zip.slice();
    new DataView(zip64.buffer).setUint16(end + 10, 0xffff, true);
    expect(problemOf(() => readZipDirectory(zip64))).toBe("zip64");
  });

  it("refuses a directory that points past its own end", () => {
    const zip = zipBytes(ENTRIES).slice();
    const end = zip.byteLength - 22;
    new DataView(zip.buffer).setUint32(end + 16, end, true);
    expect(problemOf(() => readZipDirectory(zip))).toBe("malformed");
  });

  it("refuses a directory whose entries are not where it says", () => {
    const zip = zipBytes(ENTRIES).slice();
    const end = zip.byteLength - 22;
    const view = new DataView(zip.buffer);
    const offset = view.getUint32(end + 16, true);
    view.setUint32(offset, 0, true);
    expect(problemOf(() => readZipDirectory(zip))).toBe("malformed");
  });
});

describe("readZipEntry", () => {
  it.each([
    false,
    true,
  ])("reads an entry (deflated: %s)", async (compression) => {
    const zip = zipBytes(ENTRIES, compression);
    const entry = readZipDirectory(zip).entries.find(
      (e) => e.name === "dir/b.xml",
    );
    if (!entry) {
      throw new Error("missing entry");
    }
    const text = new TextDecoder().decode(
      await readZipEntry(zip, entry, 10_000),
    );
    expect(text).toBe(ENTRIES["dir/b.xml"]);
  });

  it.each([
    false,
    true,
  ])("stops at the limit whatever the entry declares (deflated: %s)", async (compression) => {
    const zip = zipBytes(ENTRIES, compression);
    const entry = readZipDirectory(zip).entries.find(
      (e) => e.name === "dir/b.xml",
    );
    if (!entry) {
      throw new Error("missing entry");
    }
    await expect(readZipEntry(zip, entry, 100)).rejects.toBeInstanceOf(
      ZipError,
    );
  });

  it("refuses an entry with no local header or an unknown method", async () => {
    const zip = zipBytes(ENTRIES);
    const [entry] = readZipDirectory(zip).entries;
    await expect(
      readZipEntry(zip, { ...entry, localOffset: zip.byteLength - 4 }, 100),
    ).rejects.toBeInstanceOf(ZipError);
    await expect(
      readZipEntry(zip, { ...entry, method: 99 }, 100),
    ).rejects.toBeInstanceOf(ZipError);
    await expect(
      readZipEntry(zip, { ...entry, compressedSize: zip.byteLength }, 100),
    ).rejects.toBeInstanceOf(ZipError);
  });
});
