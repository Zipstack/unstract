import { objectKey } from "@v1/lib/pdf/pdfjs";
import {
  openSpreadsheet,
  type SpreadsheetHandle,
} from "@v1/lib/spreadsheet/client";
import {
  type BlockRequest,
  type SheetMeta,
  SpreadsheetError,
  type SpreadsheetFailure,
  type SpreadsheetSource,
} from "@v1/lib/spreadsheet/types";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

export type SpreadsheetState =
  | { status: "empty" }
  | { status: "loading" }
  | { status: "failed"; failure: SpreadsheetFailure }
  | { status: "ready"; sheets: readonly SheetMeta[] };

export interface SpreadsheetDocument {
  state: SpreadsheetState;
  /** Opens the same source again, after a failure. */
  retry: () => void;
  /** The display text of a block of cells. Fails once the viewer has failed. */
  rows: (request: BlockRequest) => Promise<string[][]>;
  /**
   * Reads a cut-short sheet again, up to the "Load all" limit. Resolves with
   * why it failed, or null; a failure here is the sheet's, not the file's.
   */
  loadAll: (sheet: number) => Promise<SpreadsheetFailure | null>;
  /**
   * Sheets loaded in full that the viewer could not load again after it
   * restarted, and why; they show their first rows again.
   */
  loadFailures: ReadonlyMap<number, SpreadsheetFailure["kind"]>;
  /** Sheets the workbook has past those it keeps. */
  omittedSheets: number;
}

type LoadFailures = ReadonlyMap<number, SpreadsheetFailure["kind"]>;

const NO_FAILURES: LoadFailures = new Map();

/** A failure that leaves the worker gone, so the file must be opened again. */
function endsWorker(failure: SpreadsheetFailure): boolean {
  return failure.kind === "timeout" || failure.kind === "stopped";
}

/** One open attempt. A new object means a new attempt, even for the same source. */
interface OpenRequest {
  key: string;
  source: SpreadsheetSource | null;
}

function sourceKey(source: SpreadsheetSource | null): string {
  return source === null
    ? "none"
    : `${source.format}:${objectKey(source.data)}`;
}

const CLOSED: SpreadsheetFailure = { kind: "failed", message: "Not open." };

function loadedOn(
  loaded: WeakMap<SpreadsheetHandle, Set<number>>,
  target: SpreadsheetHandle,
): Set<number> {
  let sheets = loaded.get(target);
  if (!sheets) {
    sheets = new Set();
    loaded.set(target, sheets);
  }
  return sheets;
}

function merged(
  previous: LoadFailures,
  added: ReadonlyMap<number, SpreadsheetFailure["kind"]>,
): LoadFailures {
  return added.size === 0 ? previous : new Map([...previous, ...added]);
}

function failureOf(error: unknown): SpreadsheetFailure {
  return error instanceof SpreadsheetError
    ? error.failure
    : { kind: "failed", message: "The spreadsheet didn't load." };
}

/**
 * Opens a spreadsheet in its worker and tracks it through loading, failure
 * and ready. It reopens only when the bytes or the format change; the worker
 * is stopped when the source changes or the component unmounts. A read that
 * times out or finds the worker gone fails the whole document, since the
 * worker that held it no longer exists. A "Load all" that times out, or
 * finds the worker gone, ends the worker too, but the file did open: it is
 * opened again in the background, the sheets loaded in full are loaded again,
 * and only then does the new worker take over.
 */
export function useSpreadsheet(
  source: SpreadsheetSource | null,
  open: typeof openSpreadsheet = openSpreadsheet,
): SpreadsheetDocument {
  const key = sourceKey(source);
  const [request, setRequest] = useState<OpenRequest>({ key, source });
  const [result, setResult] = useState<{
    request: OpenRequest;
    state: SpreadsheetState;
    handle: SpreadsheetHandle | null;
    loadFailures: LoadFailures;
    omittedSheets: number;
  } | null>(null);

  // The latest opener, so a caller passing a new function each render does
  // not reopen the file; only a new source or a retry does.
  const openRef = useRef(open);
  useLayoutEffect(() => {
    openRef.current = open;
  }, [open]);
  // Workers opened again after a timeout, stopped with the document's own.
  const reopenedRef = useRef(new Set<SpreadsheetHandle>());

  let current = request;
  if (request.key !== key) {
    // Adjusting state during render: the new source wins before any effect runs.
    current = { key, source };
    setRequest(current);
  }

  useEffect(() => {
    if (request.source === null) {
      return;
    }
    let live = true;
    const handle = openRef.current(request.source);
    handle.info.then(
      (info) => {
        if (live) {
          setResult({
            request,
            state: { status: "ready", sheets: info.sheets },
            handle,
            loadFailures: NO_FAILURES,
            omittedSheets: info.omittedSheets ?? 0,
          });
        }
      },
      (error: unknown) => {
        if (live) {
          setResult({
            request,
            state: { status: "failed", failure: failureOf(error) },
            handle: null,
            loadFailures: NO_FAILURES,
            omittedSheets: 0,
          });
        }
      },
    );
    const reopened = reopenedRef.current;
    return () => {
      live = false;
      handle.destroy();
      for (const extra of reopened) {
        extra.destroy();
      }
      reopened.clear();
    };
  }, [request]);

  const state: SpreadsheetState =
    current.source === null
      ? { status: "empty" }
      : result?.request === current
        ? result.state
        : { status: "loading" };
  const handle = result?.request === current ? result.handle : null;
  const loadFailures =
    result?.request === current ? result.loadFailures : NO_FAILURES;
  const omittedSheets = result?.request === current ? result.omittedSheets : 0;

  // The sheets each worker holds in full.
  const loadedRef = useRef(new WeakMap<SpreadsheetHandle, Set<number>>());
  // How many "Load all" each worker is running.
  const busyRef = useRef(new WeakMap<SpreadsheetHandle, number>());
  // The worker that replaces each one that ended, or null if none could.
  const revivalsRef = useRef(
    new WeakMap<SpreadsheetHandle, Promise<SpreadsheetHandle | null>>(),
  );

  /**
   * A failure that ends the worker ends the document too, unless that worker
   * has already been replaced.
   */
  const failWith = useCallback(
    (error: unknown, failed: SpreadsheetHandle) => {
      if (!(error instanceof SpreadsheetError)) {
        return;
      }
      const { failure } = error;
      if (
        failure.kind === "stopped" &&
        ((busyRef.current.get(failed) ?? 0) > 0 ||
          revivalsRef.current.has(failed))
      ) {
        // A "Load all" on this worker opens the file again.
        return;
      }
      if (endsWorker(failure) || failure.kind === "failed") {
        setResult((previous) =>
          previous?.request === current &&
          previous.handle === failed &&
          previous.state.status === "ready"
            ? {
                ...previous,
                state: { status: "failed", failure },
                handle: null,
              }
            : previous,
        );
      }
    },
    [current],
  );

  const rows = useCallback(
    (block: BlockRequest) => {
      if (!handle) {
        return Promise.reject(new SpreadsheetError(CLOSED));
      }
      return handle.rows(block).catch((error: unknown) => {
        failWith(error, handle);
        throw error;
      });
    },
    [handle, failWith],
  );

  /**
   * Opens the file again in a new worker and loads `reload` there in full.
   * If that worker ends too, one more is opened with nothing to load, so a
   * second timeout does not end the preview.
   */
  const openAgain = useCallback(
    async (
      dead: SpreadsheetHandle,
      reload: readonly number[],
    ): Promise<SpreadsheetHandle | null> => {
      if (current.source === null) {
        return null;
      }
      const next = openRef.current(current.source);
      reopenedRef.current.add(next);
      let info: Awaited<SpreadsheetHandle["info"]>;
      try {
        info = await next.info;
      } catch (error) {
        setResult((previous) =>
          previous?.handle === dead
            ? {
                ...previous,
                state: { status: "failed", failure: failureOf(error) },
                handle: null,
              }
            : previous,
        );
        return null;
      }
      const sheets = [...info.sheets];
      const lost = new Map<number, SpreadsheetFailure["kind"]>();
      const loaded = loadedOn(loadedRef.current, next);
      let ended = false;
      for (const index of reload) {
        if (ended) {
          lost.set(index, "stopped");
          continue;
        }
        try {
          sheets[index] = await next.loadAll(index);
          loaded.add(index);
        } catch (error) {
          const failure = failureOf(error);
          lost.set(index, failure.kind);
          ended = endsWorker(failure);
        }
      }
      if (ended) {
        for (const index of loaded) {
          lost.set(index, "stopped");
        }
        const last = await openAgain(dead, []);
        if (last) {
          setResult((previous) =>
            previous?.handle === last
              ? {
                  ...previous,
                  loadFailures: merged(previous.loadFailures, lost),
                }
              : previous,
          );
        }
        return last;
      }
      setResult((previous) =>
        previous?.handle === dead
          ? {
              ...previous,
              handle: next,
              state: { status: "ready", sheets },
              loadFailures: merged(previous.loadFailures, lost),
            }
          : previous,
      );
      return next;
    },
    [current],
  );

  /** The worker that replaces `dead`, opened once however many ask. */
  const revive = useCallback(
    (dead: SpreadsheetHandle, timedOut: number) => {
      let revival = revivalsRef.current.get(dead);
      if (!revival) {
        const reload = [...loadedOn(loadedRef.current, dead)].filter(
          (index) => index !== timedOut,
        );
        revival = openAgain(dead, reload);
        revivalsRef.current.set(dead, revival);
      }
      return revival;
    },
    [openAgain],
  );

  const loadAllOn = useCallback(
    async (
      target: SpreadsheetHandle,
      sheet: number,
      retried: boolean,
    ): Promise<SpreadsheetFailure | null> => {
      const busy = busyRef.current;
      busy.set(target, (busy.get(target) ?? 0) + 1);
      try {
        const meta = await target.loadAll(sheet);
        loadedOn(loadedRef.current, target).add(sheet);
        setResult((previous) => {
          if (
            previous?.handle !== target ||
            previous.state.status !== "ready"
          ) {
            return previous;
          }
          const sheets = previous.state.sheets.map((existing, index) =>
            index === sheet ? meta : existing,
          );
          const failures = new Map(previous.loadFailures);
          failures.delete(sheet);
          return {
            ...previous,
            state: { status: "ready", sheets },
            loadFailures: failures,
          };
        });
        return null;
      } catch (error) {
        const failure = failureOf(error);
        if (!endsWorker(failure)) {
          return failure;
        }
        const revival = revive(target, sheet);
        if (failure.kind === "timeout" || retried) {
          return failure;
        }
        // It was only waiting when the worker ended: try it on the new one.
        const next = await revival;
        return next ? loadAllOn(next, sheet, true) : failure;
      } finally {
        busy.set(target, (busy.get(target) ?? 1) - 1);
      }
    },
    [revive],
  );

  const loadAll = useCallback(
    (sheet: number): Promise<SpreadsheetFailure | null> =>
      handle ? loadAllOn(handle, sheet, false) : Promise.resolve(CLOSED),
    [handle, loadAllOn],
  );

  const retry = useCallback(() => {
    setRequest((previous) => ({ ...previous }));
  }, []);

  return { state, retry, rows, loadAll, loadFailures, omittedSheets };
}
