import { sampleWorkbook, workbookBytes } from "@v1/test/fixtures/spreadsheets";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CLOSED_MESSAGE, openSpreadsheet, type WorkerLike } from "./client";
import { createSpreadsheetHost } from "./host";
import { MAX_FILE_BYTES } from "./limits";
import {
  type SheetMeta,
  SpreadsheetError,
  type SpreadsheetFailure,
  type SpreadsheetSource,
  type WorkerReply,
  type WorkerRequest,
} from "./types";

/**
 * A worker that runs the real host in this thread, one request at a time as
 * the real one does, or holds its replies.
 */
class FakeWorker implements WorkerLike {
  onmessage: ((event: MessageEvent<WorkerReply>) => void) | null = null;
  onerror: ((event: ErrorEvent) => void) | null = null;
  onmessageerror: ((event: MessageEvent) => void) | null = null;
  readonly sent: { message: WorkerRequest; transfer: Transferable[] }[] = [];
  terminated = false;
  private readonly host = createSpreadsheetHost();
  private queue: Promise<void> = Promise.resolve();

  constructor(private readonly respond = true) {}

  postMessage(message: WorkerRequest, transfer: Transferable[]): void {
    this.sent.push({ message, transfer });
    // As a real worker does: what is transferred is detached from the page.
    const delivered = structuredClone(message, { transfer });
    if (!this.respond) {
      return;
    }
    this.queue = this.queue.then(async () => {
      this.reply(await this.host.handle(delivered));
    });
  }

  reply(reply: WorkerReply): void {
    this.onmessage?.({ data: reply } as MessageEvent<WorkerReply>);
  }

  terminate(): void {
    this.terminated = true;
  }
}

function source(rows = 25): SpreadsheetSource {
  return {
    kind: "spreadsheet",
    data: workbookBytes(sampleWorkbook(rows), "xlsx"),
    format: "xlsx",
  };
}

async function failureOf(
  promise: Promise<unknown>,
): Promise<SpreadsheetFailure> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof SpreadsheetError) {
      return error.failure;
    }
    throw error;
  }
  throw new Error("expected a failure");
}

afterEach(() => {
  vi.useRealTimers();
});

describe("openSpreadsheet", () => {
  it("opens a file and reads rows and whole sheets through the worker", async () => {
    const worker = new FakeWorker();
    const handle = openSpreadsheet(source(), { createWorker: () => worker });
    const info = await handle.info;
    expect(info.sheets.map((sheet) => sheet.name)).toEqual(["Data", "Empty"]);
    expect(
      await handle.rows({
        sheet: 0,
        rowStart: 0,
        rowEnd: 1,
        columnStart: 0,
        columnEnd: 2,
      }),
    ).toEqual([["Name", "Pct"]]);
    expect(await handle.loadAll(0)).toMatchObject({
      name: "Data",
      truncated: false,
    });
    handle.destroy();
    expect(worker.terminated).toBe(true);
  });

  it("sends a copy of the bytes, so the caller's stay usable", async () => {
    const worker = new FakeWorker();
    const original = source();
    const length = original.data.byteLength;
    await openSpreadsheet(original, { createWorker: () => worker }).info;
    const [{ message, transfer }] = worker.sent;
    expect(message.type).toBe("open");
    expect(transfer).toHaveLength(1);
    expect(transfer[0]).not.toBe(
      original.data instanceof Uint8Array
        ? original.data.buffer
        : original.data,
    );
    expect(original.data.byteLength).toBe(length);

    const fromBuffer = new FakeWorker();
    const buffer = workbookBytes(sampleWorkbook(), "xlsx").slice().buffer;
    await openSpreadsheet(
      { kind: "spreadsheet", data: buffer, format: "xlsx" },
      { createWorker: () => fromBuffer },
    ).info;
    expect(buffer.byteLength).toBeGreaterThan(0);
  });

  it("refuses a file over the size limit without starting a worker", async () => {
    const createWorker = vi.fn(() => new FakeWorker());
    const handle = openSpreadsheet(
      {
        kind: "spreadsheet",
        data: new Uint8Array(MAX_FILE_BYTES + 1),
        format: "xlsx",
      },
      { createWorker },
    );
    const tooLarge = { kind: "too-large", limit: "file" };
    expect(await failureOf(handle.info)).toEqual(tooLarge);
    expect(await failureOf(handle.loadAll(0))).toEqual(tooLarge);
    expect(createWorker).not.toHaveBeenCalled();
    handle.destroy();
  });

  it("passes on the worker's refusal", async () => {
    const handle = openSpreadsheet(
      {
        kind: "spreadsheet",
        data: new TextEncoder().encode("a,b"),
        format: "xlsx",
      },
      { createWorker: () => new FakeWorker() },
    );
    expect(await failureOf(handle.info)).toEqual({ kind: "unsupported" });
    expect(
      await failureOf(
        handle.rows({
          sheet: 0,
          rowStart: 0,
          rowEnd: 1,
          columnStart: 0,
          columnEnd: 1,
        }),
      ),
    ).toEqual({ kind: "unsupported" });
  });

  it("terminates a worker that takes too long, and fails what is waiting", async () => {
    vi.useFakeTimers();
    const worker = new FakeWorker(false);
    const handle = openSpreadsheet(source(), {
      createWorker: () => worker,
      timeouts: { open: 100 },
    });
    const rows = handle.rows({
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    });
    const info = failureOf(handle.info);
    const waiting = failureOf(rows);
    vi.advanceTimersByTime(100);
    expect(await info).toEqual({ kind: "timeout" });
    // Only the request that ran out of time timed out; the rest were waiting.
    expect(await waiting).toEqual({ kind: "stopped" });
    expect(worker.terminated).toBe(true);
    expect(await failureOf(handle.loadAll(0))).toEqual({ kind: "stopped" });
  });

  it("times a request from when the ones before it are answered", async () => {
    vi.useFakeTimers();
    const worker = new FakeWorker(false);
    const handle = openSpreadsheet(source(), {
      createWorker: () => worker,
      timeouts: { open: 50, rows: 100, loadAll: 600 },
    });
    const sheet: SheetMeta = {
      name: "Data",
      kind: "grid",
      hidden: false,
      rowCount: 1,
      columnCount: 1,
      totalRows: 1,
      truncated: false,
      loadable: false,
      merges: [],
      columnWidths: {},
      rowHeights: {},
    };
    worker.reply({ id: 0, ok: true, type: "open", info: { sheets: [sheet] } });
    await handle.info;
    const loaded = handle.loadAll(0);
    const rows = handle.rows({
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    });
    // The read waits behind the load: past its own 100 ms it is not timed.
    vi.advanceTimersByTime(500);
    expect(worker.terminated).toBe(false);
    worker.reply({ id: 1, ok: true, type: "loadAll", sheet });
    await loaded;
    vi.advanceTimersByTime(99);
    expect(worker.terminated).toBe(false);
    const waiting = failureOf(rows);
    vi.advanceTimersByTime(1);
    expect(await waiting).toEqual({ kind: "timeout" });
    expect(worker.terminated).toBe(true);
  });

  it("keeps the worker after a Load all fails, so rows can still be read", async () => {
    const worker = new FakeWorker(false);
    const handle = openSpreadsheet(source(), { createWorker: () => worker });
    worker.reply({ id: 0, ok: true, type: "open", info: { sheets: [] } });
    await handle.info;
    const loaded = failureOf(handle.loadAll(0));
    worker.reply({
      id: 1,
      ok: false,
      failure: {
        kind: "failed",
        message: "The rest of this sheet could not be read.",
      },
    });
    expect(await loaded).toEqual({
      kind: "failed",
      message: "The rest of this sheet could not be read.",
    });
    expect(worker.terminated).toBe(false);
    const rows = handle.rows({
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    });
    worker.reply({ id: 2, ok: true, type: "rows", rows: [["a"]] });
    expect(await rows).toEqual([["a"]]);
  });

  it("leaves a healthy worker running after every request is answered", async () => {
    vi.useFakeTimers();
    const worker = new FakeWorker(false);
    const handle = openSpreadsheet(source(), {
      createWorker: () => worker,
      timeouts: { open: 50, rows: 50, loadAll: 50 },
    });
    // Sent while the open is still timed; its deadline must not be armed
    // twice, or the stray one ends the worker later.
    const rows = handle.rows({
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    });
    worker.reply({ id: 0, ok: true, type: "open", info: { sheets: [] } });
    worker.reply({ id: 1, ok: true, type: "rows", rows: [["a"]] });
    await handle.info;
    await rows;
    vi.advanceTimersByTime(1000);
    expect(worker.terminated).toBe(false);
  });

  it("ends the worker when it refuses the file, failing later reads for the same reason", async () => {
    const worker = new FakeWorker();
    const handle = openSpreadsheet(
      {
        kind: "spreadsheet",
        data: new TextEncoder().encode("a,b"),
        format: "xlsx",
      },
      { createWorker: () => worker },
    );
    const rows = handle.rows({
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    });
    expect(await failureOf(rows)).toEqual({ kind: "unsupported" });
    expect(await failureOf(handle.loadAll(0))).toEqual({ kind: "unsupported" });
    expect(worker.terminated).toBe(true);
  });

  it("fails everything when the worker cannot load or crashes", async () => {
    for (const event of ["onerror", "onmessageerror"] as const) {
      const worker = new FakeWorker(false);
      const handle = openSpreadsheet(source(), { createWorker: () => worker });
      const info = failureOf(handle.info);
      worker[event]?.(new Event("error") as ErrorEvent & MessageEvent);
      expect(await info).toEqual({ kind: "stopped" });
    }
  });

  it("fails as closed after destroy, and ignores late or unknown replies", async () => {
    const worker = new FakeWorker(false);
    const handle = openSpreadsheet(source(), { createWorker: () => worker });
    const info = failureOf(handle.info);
    handle.destroy();
    expect(await info).toEqual({ kind: "failed", message: CLOSED_MESSAGE });
    worker.reply({ id: 0, ok: true, type: "rows", rows: [] });
    worker.reply({ id: 99, ok: true, type: "rows", rows: [] });
    expect(
      await failureOf(
        handle.rows({
          sheet: 0,
          rowStart: 0,
          rowEnd: 1,
          columnStart: 0,
          columnEnd: 1,
        }),
      ),
    ).toEqual({ kind: "failed", message: CLOSED_MESSAGE });
  });

  it("fails when the worker cannot be created", async () => {
    const handle = openSpreadsheet(source(), {
      createWorker: () => {
        throw new Error("no workers here");
      },
    });
    expect(await failureOf(handle.info)).toEqual({
      kind: "failed",
      message: "The spreadsheet viewer could not start.",
    });
  });

  it("rejects a reply of the wrong type", async () => {
    const worker = new FakeWorker(false);
    const handle = openSpreadsheet(source(), { createWorker: () => worker });
    const info = failureOf(handle.info);
    worker.reply({ id: 0, ok: true, type: "rows", rows: [] });
    expect(await info).toEqual({
      kind: "failed",
      message: "Unexpected reply.",
    });
    const rows = failureOf(
      handle.rows({
        sheet: 0,
        rowStart: 0,
        rowEnd: 1,
        columnStart: 0,
        columnEnd: 1,
      }),
    );
    worker.reply({ id: 1, ok: true, type: "loadAll", sheet: {} as never });
    expect(await rows).toEqual({
      kind: "failed",
      message: "Unexpected reply.",
    });
    const all = failureOf(handle.loadAll(0));
    worker.reply({ id: 2, ok: true, type: "rows", rows: [] });
    expect(await all).toEqual({ kind: "failed", message: "Unexpected reply." });
  });
});
