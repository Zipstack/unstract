/*
 * The page's side of the spreadsheet worker. `openSpreadsheet` starts one
 * worker per open file, sends it the bytes, and turns its replies into
 * promises. Every request has a deadline: past it the worker is terminated,
 * which is the one reliable way to stop SheetJS mid-parse, and every request
 * still waiting fails with a timeout. The worker runs one request at a time,
 * so a deadline starts when every earlier request has been answered: a read
 * queued behind a long "Load all" is not timed while it waits. A file the
 * worker refuses to open ends it too, so later requests fail for the same
 * reason. The worker and SheetJS load on first use, so a page that never
 * opens a spreadsheet never downloads either.
 */
import {
  LOAD_ALL_TIMEOUT_MS,
  MAX_FILE_BYTES,
  OPEN_TIMEOUT_MS,
  ROWS_TIMEOUT_MS,
} from "./limits";
import {
  type BlockRequest,
  type SheetMeta,
  SpreadsheetError,
  type SpreadsheetFailure,
  type SpreadsheetSource,
  type WorkbookInfo,
  type WorkerReply,
  type WorkerRequest,
} from "./types";

/** The part of a Worker the client uses, so tests can pass a fake. */
export interface WorkerLike {
  postMessage: (message: WorkerRequest, transfer: Transferable[]) => void;
  terminate: () => void;
  onmessage: ((event: MessageEvent<WorkerReply>) => void) | null;
  onerror: ((event: ErrorEvent) => void) | null;
  onmessageerror: ((event: MessageEvent) => void) | null;
}

export interface SpreadsheetTimeouts {
  open: number;
  rows: number;
  loadAll: number;
}

export interface OpenSpreadsheetOptions {
  createWorker?: () => WorkerLike;
  timeouts?: Partial<SpreadsheetTimeouts>;
}

export interface SpreadsheetHandle {
  /** The workbook's sheets, once the file is parsed. */
  readonly info: Promise<WorkbookInfo>;
  /** The display text of a block of cells. */
  rows: (request: BlockRequest) => Promise<string[][]>;
  /** Reads a cut-short sheet again, up to the "Load all" limit. */
  loadAll: (sheet: number) => Promise<SheetMeta>;
  /** Stops the worker; anything still waiting fails as closed. */
  destroy: () => void;
}

const DEFAULT_TIMEOUTS: SpreadsheetTimeouts = {
  open: OPEN_TIMEOUT_MS,
  rows: ROWS_TIMEOUT_MS,
  loadAll: LOAD_ALL_TIMEOUT_MS,
};

/** Why a closed handle's requests fail; the viewer never shows it. */
export const CLOSED_MESSAGE = "The spreadsheet was closed.";

function createDefaultWorker(): WorkerLike {
  return new Worker(new URL("./spreadsheet.worker.ts", import.meta.url), {
    type: "module",
    name: "spreadsheet",
  });
}

/** A copy of the bytes the worker can take, leaving the caller's intact. */
function copyOf(data: ArrayBuffer | Uint8Array): ArrayBuffer {
  if (data instanceof Uint8Array) {
    return data.slice().buffer;
  }
  return data.slice(0);
}

interface Pending {
  resolve: (reply: WorkerReply & { ok: true }) => void;
  reject: (error: SpreadsheetError) => void;
  timeout: number;
  /** Set once the request is the oldest still waiting. */
  timer: ReturnType<typeof setTimeout> | null;
}

export function openSpreadsheet(
  source: SpreadsheetSource,
  { createWorker = createDefaultWorker, timeouts }: OpenSpreadsheetOptions = {},
): SpreadsheetHandle {
  const limits = { ...DEFAULT_TIMEOUTS, ...timeouts };

  if (source.data.byteLength > MAX_FILE_BYTES) {
    const tooLarge = Promise.reject(
      new SpreadsheetError({ kind: "too-large", limit: "file" }),
    );
    tooLarge.catch(() => undefined);
    const refuse = () =>
      Promise.reject(
        new SpreadsheetError({ kind: "too-large", limit: "file" }),
      );
    return {
      info: tooLarge,
      rows: refuse,
      loadAll: refuse,
      destroy: () => undefined,
    };
  }

  const pending = new Map<number, Pending>();
  const OPEN_ID = 0;
  let nextId = OPEN_ID;
  let failure: SpreadsheetFailure | null = null;
  let worker: WorkerLike | null = null;

  /**
   * Ends the worker for good and fails everything still waiting. With a
   * `culprit`, only that request fails for `reason`; the rest, and every
   * later request, fail as `stopped`.
   */
  const shutDown = (reason: SpreadsheetFailure, culprit?: Pending) => {
    if (failure) {
      return;
    }
    failure = culprit ? { kind: "stopped" } : reason;
    worker?.terminate();
    worker = null;
    for (const entry of pending.values()) {
      if (entry.timer !== null) {
        clearTimeout(entry.timer);
      }
      entry.reject(
        new SpreadsheetError(entry === culprit ? reason : failure),
      );
    }
    pending.clear();
  };

  /** Starts the deadline of the oldest request still waiting. */
  const timeOldest = () => {
    const oldest = pending.values().next().value;
    if (oldest && oldest.timer === null) {
      oldest.timer = setTimeout(
        () => shutDown({ kind: "timeout" }, oldest),
        oldest.timeout,
      );
    }
  };

  const send = (
    request: WorkerRequest,
    timeout: number,
    transfer: Transferable[] = [],
  ): Promise<WorkerReply & { ok: true }> => {
    if (failure || !worker) {
      return Promise.reject(
        new SpreadsheetError(
          failure ?? { kind: "failed", message: CLOSED_MESSAGE },
        ),
      );
    }
    const target = worker;
    return new Promise((resolve, reject) => {
      pending.set(request.id, { resolve, reject, timeout, timer: null });
      timeOldest();
      target.postMessage(request, transfer);
    });
  };

  try {
    worker = createWorker();
  } catch {
    failure = {
      kind: "failed",
      message: "The spreadsheet viewer could not start.",
    };
  }
  if (worker) {
    worker.onmessage = (event) => {
      const reply = event.data;
      const entry = pending.get(reply.id);
      if (!entry) {
        return;
      }
      pending.delete(reply.id);
      if (entry.timer !== null) {
        clearTimeout(entry.timer);
      }
      timeOldest();
      if (reply.ok) {
        entry.resolve(reply);
      } else {
        entry.reject(new SpreadsheetError(reply.failure));
        if (reply.id === OPEN_ID) {
          shutDown(reply.failure);
        }
      }
    };
    // The worker's script failed to load (a deploy in between, offline) or it
    // crashed: nothing more will come back from it.
    worker.onerror = () => shutDown({ kind: "stopped" });
    worker.onmessageerror = () => shutDown({ kind: "stopped" });
  }

  const bytes = copyOf(source.data);
  const info = send(
    { id: nextId++, type: "open", bytes, format: source.format },
    limits.open,
    [bytes],
  ).then((reply) => {
    if (reply.type !== "open") {
      throw new SpreadsheetError({
        kind: "failed",
        message: "Unexpected reply.",
      });
    }
    return reply.info;
  });
  // A caller that only asks for rows learns of a failed open through them;
  // this keeps an unobserved `info` from being reported as unhandled.
  info.catch(() => undefined);

  return {
    info,
    rows: (request) =>
      send({ id: nextId++, type: "rows", ...request }, limits.rows).then(
        (reply) => {
          if (reply.type !== "rows") {
            throw new SpreadsheetError({
              kind: "failed",
              message: "Unexpected reply.",
            });
          }
          return reply.rows;
        },
      ),
    loadAll: (sheet) =>
      send({ id: nextId++, type: "loadAll", sheet }, limits.loadAll).then(
        (reply) => {
          if (reply.type !== "loadAll") {
            throw new SpreadsheetError({
              kind: "failed",
              message: "Unexpected reply.",
            });
          }
          return reply.sheet;
        },
      ),
    destroy: () => shutDown({ kind: "failed", message: CLOSED_MESSAGE }),
  };
}
