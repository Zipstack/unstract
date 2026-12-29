import { openSpreadsheet, SpreadsheetError } from "@v1";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

const CLOSED = { kind: "failed", message: "Not open." };

const NO_FAILURES = new Map();

/** A failure that leaves the worker gone, so the file must be opened again. */
function endsWorker(failure) {
  return failure.kind === "timeout" || failure.kind === "stopped";
}

function loadedOn(loaded, target) {
  let sheets = loaded.get(target);
  if (!sheets) {
    sheets = new Set();
    loaded.set(target, sheets);
  }
  return sheets;
}

function merged(previous, added) {
  return added.size === 0 ? previous : new Map([...previous, ...added]);
}

function failureOf(error) {
  return error instanceof SpreadsheetError
    ? error.failure
    : { kind: "failed", message: "The spreadsheet didn't load." };
}

/**
 * Opens a spreadsheet in its worker (the parser shared with v1) and tracks it
 * through loading, failure and ready. A read that times out or finds the
 * worker gone fails the whole spreadsheet, since the worker that held it no
 * longer exists. A "Load all" that times out, or finds the worker gone, ends
 * the worker too, but the file did open: it is opened again in the
 * background, the sheets loaded in full are loaded again, and only then does
 * the new worker take over. `loadFailures` says, by sheet, why one of those
 * could not be loaded again.
 *
 * `source` is `{ kind: "spreadsheet", data, format, name }`, or null.
 */
function useSpreadsheet(source, open = openSpreadsheet) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState(null);

  // The latest opener, so a caller passing a new function each render does
  // not reopen the file; only a new source or a retry does.
  const openRef = useRef(open);
  useLayoutEffect(() => {
    openRef.current = open;
  }, [open]);
  // Workers opened again after a timeout, stopped with the spreadsheet's own.
  const reopenedRef = useRef(new Set());
  // The sheets each worker holds in full.
  const loadedRef = useRef(new WeakMap());
  // How many "Load all" each worker is running.
  const busyRef = useRef(new WeakMap());
  // The worker that replaces each one that ended, or null if none could.
  const revivalsRef = useRef(new WeakMap());

  useEffect(() => {
    if (!source) {
      return undefined;
    }
    let live = true;
    const handle = openRef.current(source);
    handle.info.then(
      (info) => {
        if (live) {
          setResult({
            source,
            attempt,
            state: { status: "ready", sheets: info.sheets },
            handle,
            loadFailures: NO_FAILURES,
            omittedSheets: info.omittedSheets ?? 0,
          });
        }
      },
      (error) => {
        if (live) {
          setResult({
            source,
            attempt,
            state: { status: "failed", failure: failureOf(error) },
            handle: null,
            loadFailures: NO_FAILURES,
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
  }, [source, attempt]);

  const current =
    result !== null && result.source === source && result.attempt === attempt;
  let state = { status: "loading" };
  if (!source) {
    state = { status: "empty" };
  } else if (current) {
    state = result.state;
  }
  const handle = current ? result.handle : null;
  const loadFailures = current ? result.loadFailures : NO_FAILURES;
  const omittedSheets = current ? (result.omittedSheets ?? 0) : 0;

  /**
   * A failure that ends the worker ends the spreadsheet too, unless that
   * worker has already been replaced.
   */
  const failWith = useCallback((error, failed) => {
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
        previous?.handle === failed && previous.state.status === "ready"
          ? {
              ...previous,
              state: { status: "failed", failure },
              handle: null,
            }
          : previous,
      );
    }
  }, []);

  const rows = useCallback(
    (block) => {
      if (!handle) {
        return Promise.reject(new SpreadsheetError(CLOSED));
      }
      return handle.rows(block).catch((error) => {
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
    async (dead, reload) => {
      if (!source) {
        return null;
      }
      const next = openRef.current(source);
      reopenedRef.current.add(next);
      let info;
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
      const lost = new Map();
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
    [source],
  );

  /** The worker that replaces `dead`, opened once however many ask. */
  const revive = useCallback(
    (dead, timedOut) => {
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
    async (target, sheet, retried) => {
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

  /**
   * Reads a cut-short sheet again, up to the "Load all" limit. Resolves with
   * why it failed, or null; a failure here is the sheet's, not the file's.
   */
  const loadAll = useCallback(
    (sheet) =>
      handle ? loadAllOn(handle, sheet, false) : Promise.resolve(CLOSED),
    [handle, loadAllOn],
  );

  const retry = useCallback(() => setAttempt((value) => value + 1), []);

  return { state, retry, rows, loadAll, loadFailures, omittedSheets };
}

export { useSpreadsheet };
