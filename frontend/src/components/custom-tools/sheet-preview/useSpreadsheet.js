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
 * through loading, failure and ready. It reopens when the source object
 * changes or on retry; the worker stops when the source changes or the
 * component unmounts. A request that times out or finds the worker gone fails
 * the whole spreadsheet, since the worker that held it no longer exists.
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
    return () => {
      live = false;
      handle.destroy();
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

  /** A failure that ends the worker ends the spreadsheet too. */
  const failWith = useCallback(
    (error) => {
      if (!(error instanceof SpreadsheetError)) {
        return;
      }
      const { failure } = error;
      if (failure.kind === "timeout" || failure.kind === "failed") {
        setResult((previous) =>
          previous?.handle === handle && previous.state.status === "ready"
            ? {
                ...previous,
                state: { status: "failed", failure },
                handle: null,
              }
            : previous,
        );
      }
    },
    [handle],
  );

  const rows = useCallback(
    (block) => {
      if (!handle) {
        return Promise.reject(new SpreadsheetError(CLOSED));
      }
      return handle.rows(block).catch((error) => {
        failWith(error);
        throw error;
      });
    },
    [handle, failWith],
  );

  const loadAll = useCallback(
    async (sheet) => {
      if (!handle) {
        return;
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
      } catch (error) {
        failWith(error);
      }
    },
    [handle, failWith],
  );

  const retry = useCallback(() => setAttempt((value) => value + 1), []);

  return { state, retry, rows, loadAll };
}

export { useSpreadsheet };
