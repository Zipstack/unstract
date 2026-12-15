import { objectKey } from "@v1/lib/pdf/pdfjs";
import {
  openSpreadsheet,
  type SpreadsheetHandle,
} from "@v1/lib/spreadsheet/client";
import {
  type BlockRequest,
  type SheetMeta,
  type SpreadsheetFailure,
  SpreadsheetError,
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
  /** Reads a cut-short sheet again, up to the "Load all" limit. */
  loadAll: (sheet: number) => Promise<void>;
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

/**
 * Opens a spreadsheet in its worker and tracks it through loading, failure
 * and ready. It reopens only when the bytes or the format change; the worker
 * is stopped when the source changes or the component unmounts. A request
 * that times out or finds the worker gone fails the whole document, since the
 * worker that held it no longer exists.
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
  } | null>(null);

  // The latest opener, so a caller passing a new function each render does
  // not reopen the file; only a new source or a retry does.
  const openRef = useRef(open);
  useLayoutEffect(() => {
    openRef.current = open;
  }, [open]);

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
          });
        }
      },
      (error: unknown) => {
        if (live) {
          setResult({
            request,
            state: {
              status: "failed",
              failure:
                error instanceof SpreadsheetError
                  ? error.failure
                  : { kind: "failed", message: "The spreadsheet didn't load." },
            },
            handle: null,
          });
        }
      },
    );
    return () => {
      live = false;
      handle.destroy();
    };
  }, [request]);

  const state: SpreadsheetState =
    current.source === null
      ? { status: "empty" }
      : result?.request === current
        ? result.state
        : { status: "loading" };
  const handle = result?.request === current ? result.handle : null;

  /** A failure that ends the worker ends the document too. */
  const failWith = useCallback(
    (error: unknown) => {
      if (!(error instanceof SpreadsheetError)) {
        return;
      }
      const { failure } = error;
      if (failure.kind === "timeout" || failure.kind === "failed") {
        setResult((previous) =>
          previous?.request === current && previous.state.status === "ready"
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
        failWith(error);
        throw error;
      });
    },
    [handle, failWith],
  );

  const loadAll = useCallback(
    async (sheet: number) => {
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

  const retry = useCallback(() => {
    setRequest((previous) => ({ ...previous }));
  }, []);

  return { state, retry, rows, loadAll };
}
