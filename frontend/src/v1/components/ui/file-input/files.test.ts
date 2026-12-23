import { describe, expect, it } from "vitest";
import {
  type FileQueueItem,
  fileKind,
  formatFileSize,
  matchesAccept,
  partitionFiles,
  queueSummary,
} from "./files";

const file = (name: string, size = 10, type = "") =>
  new File([new Uint8Array(size)], name, { type });

describe("formatFileSize", () => {
  it.each([
    [0, "0 B"],
    [512, "512 B"],
    [1023, "1023 B"],
    [1536, "2 KB"],
    // Rounding up to 1024 of a unit carries into the next unit.
    [1024 * 1024 - 1, "1 MB"],
    [1024 * 1024 * 1024 - 1, "1 GB"],
    [1024 * 1024 * 1.25, "1.3 MB"],
    [200 * 1024 * 1024, "200 MB"],
    [3 * 1024 * 1024 * 1024, "3 GB"],
    // GB is the largest unit; a terabyte stays in it.
    [1024 ** 4, "1024 GB"],
  ])("%d bytes reads %s", (bytes, text) => {
    expect(formatFileSize(bytes)).toBe(text);
  });

  it("reads an invalid size as 0 B rather than NaN", () => {
    expect(formatFileSize(Number.NaN)).toBe("0 B");
    expect(formatFileSize(-4)).toBe("0 B");
  });
});

describe("matchesAccept", () => {
  it("takes every file when accept is empty", () => {
    expect(matchesAccept(file("a.bin"), undefined)).toBe(true);
    expect(matchesAccept(file("a.bin"), "")).toBe(true);
  });

  it("matches an extension in any case", () => {
    expect(matchesAccept(file("Report.PDF"), ".pdf")).toBe(true);
    expect(matchesAccept(file("notes.txt"), ".pdf")).toBe(false);
    expect(matchesAccept(file("pdf"), ".pdf")).toBe(false);
  });

  it("matches an extension of more than one part", () => {
    expect(matchesAccept(file("Backup.TAR.GZ"), ".tar.gz")).toBe(true);
    expect(matchesAccept(file("backup.gz"), ".tar.gz")).toBe(false);
    expect(matchesAccept(file("backup.tar.gz"), ".gz")).toBe(true);
    expect(matchesAccept(file(".pdf"), ".pdf")).toBe(false);
  });

  it("matches a MIME type or a wildcard family", () => {
    expect(matchesAccept(file("a", 1, "image/png"), "image/*")).toBe(true);
    expect(matchesAccept(file("a", 1, "text/plain"), "image/*")).toBe(false);
    expect(
      matchesAccept(file("a", 1, "application/pdf"), "application/pdf"),
    ).toBe(true);
  });

  it("takes every file for */*", () => {
    expect(matchesAccept(file("a.pdf", 1, "application/pdf"), "*/*")).toBe(
      true,
    );
    expect(matchesAccept(file("mystery"), "image/*, */*")).toBe(true);
  });

  it.each([
    ["report.csv", "application/vnd.ms-excel", "text/csv", true],
    ["REPORT.CSV", "", "text/csv", true],
    ["photo.tiff", "", "image/*", true],
    ["report.csv", "", "application/pdf", false],
    ["mystery", "", "text/csv", false],
    ["report.constructor", "", "text/csv", false],
  ])("falls back to the extension: %s (%s) against %s is %s", (name, type, accept, expected) => {
    expect(matchesAccept(file(name, 1, type), accept)).toBe(expected);
  });

  it("reads a comma list with spaces", () => {
    expect(matchesAccept(file("a.docx"), " .pdf , .docx ")).toBe(true);
  });
});

describe("partitionFiles", () => {
  it("rejects a file of another type, then one over the size limit", () => {
    const pdf = file("a.pdf", 10);
    const txt = file("b.txt", 10);
    const big = file("c.pdf", 2048);
    const { accepted, rejected } = partitionFiles([pdf, txt, big], {
      accept: ".pdf",
      maxSize: 1024,
    });
    expect(accepted).toEqual([pdf]);
    expect(rejected).toEqual([
      { file: txt, code: "type", reason: "b.txt is not a supported type." },
      { file: big, code: "size", reason: "c.pdf is larger than 1 KB." },
    ]);
  });

  it("accepts a file exactly at the size limit", () => {
    const exact = file("a.pdf", 1024);
    const over = file("b.pdf", 1025);
    const { accepted, rejected } = partitionFiles([exact, over], {
      maxSize: 1024,
    });
    expect(accepted).toEqual([exact]);
    expect(rejected).toEqual([expect.objectContaining({ file: over })]);
  });

  it("keeps only the first file when one is allowed", () => {
    const first = file("a.pdf");
    const second = file("b.pdf");
    const { accepted, rejected } = partitionFiles([first, second], {
      multiple: false,
    });
    expect(accepted).toEqual([first]);
    expect(rejected).toEqual([
      { file: second, code: "count", reason: "Only one file can be added." },
    ]);
  });

  it("does not let a rejected first file use up the single slot", () => {
    const txt = file("a.txt");
    const pdf = file("b.pdf");
    const { accepted } = partitionFiles([txt, pdf], {
      accept: ".pdf",
      multiple: false,
    });
    expect(accepted).toEqual([pdf]);
  });
});

describe("partitionFiles on a large drop", () => {
  it("keeps every file, in order", () => {
    const files = Array.from({ length: 3000 }, (_, i) =>
      file(i % 3 === 0 ? `${i}.txt` : `${i}.pdf`, 0),
    );
    const { accepted, rejected } = partitionFiles(files, { accept: ".pdf" });
    expect(accepted).toEqual(files.filter((f) => f.name.endsWith(".pdf")));
    expect(rejected.map((r) => r.file)).toEqual(
      files.filter((f) => f.name.endsWith(".txt")),
    );
  });
});

describe("fileKind", () => {
  it.each([
    ["scan.pdf", "", "document"],
    ["photo.bin", "image/png", "image"],
    ["photo.JPG", "", "image"],
    ["sheet.xlsx", "", "spreadsheet"],
    ["data.csv", "", "spreadsheet"],
    ["bundle.zip", "", "archive"],
    ["schema.json", "", "data"],
    ["mystery", "", "other"],
    // A property every object inherits is not an extension.
    ["report.constructor", "", "other"],
  ])("%s (%s) is %s", (name, type, kind) => {
    expect(fileKind(name, type)).toBe(kind);
  });
});

describe("queueSummary", () => {
  const item = (id: string, status: FileQueueItem["status"]) =>
    ({ id, name: `${id}.pdf`, size: 1, status }) as const;

  it("counts each status present, in queue order of interest", () => {
    expect(
      queueSummary([
        item("a", "done"),
        item("b", "failed"),
        item("c", "uploading"),
        item("d", "queued"),
        item("e", "rejected"),
        item("f", "done"),
      ]),
    ).toBe(
      "6 files: 2 uploaded, 1 uploading, 1 queued, 1 failed, 1 not accepted",
    );
  });

  it("reads one file in the singular and an empty queue as no files", () => {
    expect(queueSummary([item("a", "done")])).toBe("1 file: 1 uploaded");
    expect(queueSummary([])).toBe("No files");
  });
});
