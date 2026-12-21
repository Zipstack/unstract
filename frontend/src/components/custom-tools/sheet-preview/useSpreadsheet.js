import { openSpreadsheet, SpreadsheetError } from "@v1";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

const CLOSED = { kind: "failed", message: "Not open." };

function failureOf(error) {
  return error instanceof SpreadsheetError
    ? error.failure
    : { kind: "failed", message: "The spreadsheet didn't load." };
}

/**
 * Opens a spreadsheet in its worker (the parser shared with v1) and tracks it
 * through loading, failure and ready. A read that times out or finds the
 * worker gone fails the whole spreadsheet, since the worker that held it no
 * longer exists. A "Load all" that times out ends the worker too, but the
 * file did open: it is opened again in the background and the spreadsheet
 * stays as it was.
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
  // Every "Load all" queued on a worker fails when it times out; only the
  // first opens the file again.
  const retiredRef = useRef(new WeakSet());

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

  /**
   * A failure that ends the worker ends the spreadsheet too, unless that
   * worker has already been replaced.
   */
  const failWith = useCallback((error, failed) => {
    if (!(error instanceof SpreadsheetError)) {
      return;
    }
    const { failure } = error;
    if (failure.kind === "timeout" || failure.kind === "failed") {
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

  /** Opens the file again in place of a worker a timeout ended. */
  const reopen = useCallback(
    (dead) => {
      if (!source) {
        return;
      }
      const next = openRef.current(source);
      reopenedRef.current.add(next);
      setResult((previous) =>
        previous?.handle === dead ? { ...previous, handle: next } : previous,
      );
      next.info.then(
        (info) =>
          setResult((previous) =>
            previous?.handle === next
              ? {
                  ...previous,
                  state: { status: "ready", sheets: info.sheets },
                }
              : previous,
          ),
        (error) =>
          setResult((previous) =>
            previous?.handle === next
              ? {
                  ...previous,
                  state: { status: "failed", failure: failureOf(error) },
                  handle: null,
                }
              : previous,
          ),
      );
    },
    [source],
  );

  /**
   * Reads a cut-short sheet again, up to the "Load all" limit. Resolves with
   * why it failed, or null; a failure here is the sheet's, not the file's.
   */
  const loadAll = useCallback(
    async (sheet) => {
      if (!handle) {
        return CLOSED;
      }
      try {
        const meta = await handle.loadAll(sheet);
        setResult((previous) => {
          if (
            previous?.handle !== handle ||
            previous.state.status !== "ready"
          ) {
            return previous;
          }
          const sheets = previous.state.sheets.map((existing, index) =>
            index === sheet ? meta : existing,
          );
          return { ...previous, state: { status: "ready", sheets } };
        });
        return null;
      } catch (error) {
        const failure = failureOf(error);
        if (failure.kind === "timeout" && !retiredRef.current.has(handle)) {
          retiredRef.current.add(handle);
          reopen(handle);
        }
        return failure;
      }
    },
    [handle, reopen],
  );

  const retry = useCallback(() => setAttempt((value) => value + 1), []);

  return { state, retry, rows, loadAll };
}

export { useSpreadsheet };
