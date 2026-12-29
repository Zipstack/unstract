import {
  craftedZip,
  withDeclaredSize,
  zipBytes,
} from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { MAX_UNPACKED_BYTES } from "./limits";
import {
  measureUnpacked,
  readZipDirectory,
  readZipEntry,
  ZipError,
} from "./zip";

const ENTRIES = { "a.txt": "hello", "dir/b.xml": "<x>".repeat(500) };

/** A size SheetJS would allocate for, far past MAX_UNPACKED_BYTES. */
const HUGE = 3 * 1024 * 1024 * 1024;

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
    expect(readZipDirectory(craftedZip({})).unpackedBytes).toBe(5);
    expect(
      readZipDirectory(craftedZip({ localSize: HUGE })).unpackedBytes,
    ).toBe(HUGE);
  });

  it("counts a size a zip64 extra field declares in either header", () => {
    // Both halves of the 64-bit size count.
    const size = 2 ** 33 + 7;
    expect(
      readZipDirectory(craftedZip({ localZip64: size })).unpackedBytes,
    ).toBe(size);
    expect(
      readZipDirectory(craftedZip({ centralZip64: size })).unpackedBytes,
    ).toBe(size);
  });

  it("finds a zip64 record behind another extra-field record", () => {
    expect(
      readZipDirectory(craftedZip({ localZip64: HUGE, timestampFirst: true }))
        .unpackedBytes,
    ).toBe(HUGE);
  });

  it("refuses a zip64 record too short to hold both sizes", () => {
    expect(
      problemOf(() =>
        readZipDirectory(craftedZip({ localZip64: HUGE, zip64Length: 8 })),
      ),
    ).toBe("malformed");
  });

  it("refuses a second end record SheetJS would take instead", () => {
    // SheetJS takes the last signature it finds, from four bytes before the
    // end; one in the last 21 bytes has no room for a record.
    const trailer = new Uint8Array([0, 0x50, 0x4b, 0x05, 0x06, 0, 0, 0]);
    expect(problemOf(() => readZipDirectory(craftedZip({ trailer })))).toBe(
      "malformed",
    );
  });

  it("refuses an end record whose two entry counts differ", () => {
    // SheetJS counts this disk's entries; the guard must see the same ones.
    expect(
      problemOf(() => readZipDirectory(craftedZip({ diskEntries: 2 }))),
    ).toBe("malformed");
  });

  it("takes an entry's method from its local header, as SheetJS does", () => {
    const zip = craftedZip({ deflate: true });
    // The central header says stored; SheetJS never reads it.
    new DataView(zip.buffer).setUint16(
      zip.byteLength - 22 - 46 - 5 + 10,
      0,
      true,
    );
    expect(readZipDirectory(zip).entries[0].method).toBe(8);
  });

  it("refuses an entry whose local header names it differently", () => {
    expect(
      problemOf(() =>
        readZipDirectory(
          craftedZip({ name: "a.txt", localName: "content.xml" }),
        ),
      ),
    ).toBe("malformed");
  });

  it("names an entry by its bytes, one character each, as SheetJS does", () => {
    const zip = craftedZip({ name: "é.xml" });
    expect(readZipDirectory(zip).entries[0].name).toBe("\u00c3\u00a9.xml");
  });

  it("takes a stored entry's size from the central zip64 record when the local header has extras", () => {
    const zip = craftedZip({ localZip64: 5, centralZip64Compressed: 40 });
    expect(readZipDirectory(zip).entries[0].storedSize).toBe(40);
    // Without a local extra field SheetJS keeps the local size.
    const plain = craftedZip({ centralZip64Compressed: 40 });
    expect(readZipDirectory(plain).entries[0].storedSize).toBe(5);
  });

  it("refuses an entry whose local header is missing", () => {
    const zip = craftedZip({});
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
    new DataView(zip64.buffer).setUint16(end + 8, 0xffff, true);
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
      readZipEntry(zip, { ...entry, dataStart: zip.byteLength - 4 }, 100),
    ).rejects.toBeInstanceOf(ZipError);
    await expect(
      readZipEntry(zip, { ...entry, method: 99 }, 100),
    ).rejects.toBeInstanceOf(ZipError);
    await expect(
      readZipEntry(zip, { ...entry, compressedSize: zip.byteLength }, 100),
    ).rejects.toBeInstanceOf(ZipError);
  });
});

describe("measureUnpacked", () => {
  const content = new Uint8Array(5 * 1024 * 1024);

  it("counts what an entry inflates to, whatever its headers declare", async () => {
    // Both headers say 0, and SheetJS would still inflate all of it.
    const zip = craftedZip({
      content,
      deflate: true,
      localSize: 0,
      centralSize: 0,
    });
    const directory = readZipDirectory(zip);
    expect(directory.unpackedBytes).toBe(0);
    expect(await measureUnpacked(zip, directory, MAX_UNPACKED_BYTES)).toBe(
      content.length,
    );
  });

  it("stops counting once past the limit", async () => {
    const zip = craftedZip({ content, deflate: true, localSize: 0 });
    const counted = await measureUnpacked(zip, readZipDirectory(zip), 1000);
    expect(counted).toBeGreaterThan(1000);
    expect(counted).toBeLessThan(content.length);
  });

  it("refuses a deflated stream that runs past its stated size", async () => {
    // SheetJS inflates until the stream ends, so a short size must not
    // cut the count short.
    const full = craftedZip({ content, deflate: true });
    const short = craftedZip({
      content,
      deflate: true,
      centralCompressed: readZipDirectory(full).entries[0].compressedSize - 100,
    });
    await expect(
      measureUnpacked(short, readZipDirectory(short), MAX_UNPACKED_BYTES),
    ).rejects.toBeInstanceOf(ZipError);
  });

  it("counts every entry toward one total", async () => {
    const zip = zipBytes({
      "a.xml": "a".repeat(600),
      "b.xml": "b".repeat(600),
    });
    expect(await measureUnpacked(zip, readZipDirectory(zip), 1000)).toBe(1200);
  });

  it("counts a stored entry by the size SheetJS copies", async () => {
    const zip = craftedZip({ localZip64: 5, centralZip64Compressed: 40 });
    expect(
      await measureUnpacked(zip, readZipDirectory(zip), MAX_UNPACKED_BYTES),
    ).toBe(40);
  });

  it("counts a stored entry by the size its local header gives", async () => {
    const zip = craftedZip();
    expect(
      await measureUnpacked(zip, readZipDirectory(zip), MAX_UNPACKED_BYTES),
    ).toBe(5);
  });
});
