import { act, renderHook, waitFor } from "@testing-library/react";
import type { SpreadsheetHandle } from "@v1/lib/spreadsheet/client";
import {
  type SheetMeta,
  SpreadsheetError,
  type SpreadsheetSource,
  type WorkbookInfo,
} from "@v1/lib/spreadsheet/types";
import { describe, expect, it, vi } from "vitest";
import { useSpreadsheet } from "./useSpreadsheet";

const META: SheetMeta = {
  name: "Data",
  kind: "grid",
  hidden: false,
  rowCount: 10,
  columnCount: 2,
  totalRows: 50,
  truncated: true,
  merges: [],
  columnWidths: {},
  rowHeights: {},
};

function source(): SpreadsheetSource {
  return {
    kind: "spreadsheet",
    data: new Uint8Array([1, 2, 3]),
    format: "xlsx",
  };
}

/** A handle whose promises the test settles. */
function fakeHandle(info: Promise<WorkbookInfo>) {
  const handle = {
    info,
    rows: vi.fn(async () => [["a"]]),
    loadAll: vi.fn(async () => ({ ...META, rowCount: 50, truncated: false })),
    destroy: vi.fn(),
  } satisfies SpreadsheetHandle;
  info.catch(() => undefined);
  return handle;
}

describe("useSpreadsheet", () => {
  it("is empty without a source and never opens one", () => {
    const open = vi.fn();
    const { result } = renderHook(() => useSpreadsheet(null, open));
    expect(result.current.state).toEqual({ status: "empty" });
    expect(open).not.toHaveBeenCalled();
  });

  it("loads, becomes ready, reads rows and loads a sheet in full", async () => {
    const handle = fakeHandle(Promise.resolve({ sheets: [META] }));
    const open = vi.fn(() => handle);
    const { result } = renderHook(({ s }) => useSpreadsheet(s, open), {
      initialProps: { s: source() },
    });
    expect(result.current.state).toEqual({ status: "loading" });
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    const block = {
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    };
    expect(await result.current.rows(block)).toEqual([["a"]]);
    await act(() => result.current.loadAll(0));
    expect(result.current.state).toEqual({
      status: "ready",
      sheets: [{ ...META, rowCount: 50, truncated: false }],
    });
  });

  it("keeps the same document for the same bytes, and stops it on unmount", async () => {
    const handle = fakeHandle(Promise.resolve({ sheets: [META] }));
    const open = vi.fn(() => handle);
    const first = source();
    const { rerender, unmount } = renderHook(
      ({ s }) => useSpreadsheet(s, open),
      {
        initialProps: { s: first },
      },
    );
    rerender({ s: { ...first } });
    expect(open).toHaveBeenCalledTimes(1);
    unmount();
    expect(handle.destroy).toHaveBeenCalled();
  });

  it("reports a failure to open, and opens again on retry", async () => {
    const failing = fakeHandle(
      Promise.reject(new SpreadsheetError({ kind: "encrypted" })),
    );
    const working = fakeHandle(Promise.resolve({ sheets: [META] }));
    const open = vi
      .fn()
      .mockReturnValueOnce(failing)
      .mockReturnValueOnce(working);
    const { result } = renderHook(({ s }) => useSpreadsheet(s, open), {
      initialProps: { s: source() },
    });
    await waitFor(() =>
      expect(result.current.state).toEqual({
        status: "failed",
        failure: { kind: "encrypted" },
      }),
    );
    act(() => result.current.retry());
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    expect(failing.destroy).toHaveBeenCalled();
  });

  it("names an unexpected error as a plain failure", async () => {
    const open = vi.fn(() => fakeHandle(Promise.reject(new Error("boom"))));
    const { result } = renderHook(({ s }) => useSpreadsheet(s, open), {
      initialProps: { s: source() },
    });
    await waitFor(() =>
      expect(result.current.state).toEqual({
        status: "failed",
        failure: { kind: "failed", message: "The spreadsheet didn't load." },
      }),
    );
  });

  it("fails the document when the worker times out mid-read", async () => {
    const handle = fakeHandle(Promise.resolve({ sheets: [META] }));
    handle.rows.mockRejectedValueOnce(
      new SpreadsheetError({ kind: "timeout" }),
    );
    const { result } = renderHook(({ s }) => useSpreadsheet(s, () => handle), {
      initialProps: { s: source() },
    });
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    const block = {
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    };
    await act(async () => {
      await expect(result.current.rows(block)).rejects.toBeInstanceOf(
        SpreadsheetError,
      );
    });
    expect(result.current.state).toEqual({
      status: "failed",
      failure: { kind: "timeout" },
    });
    // Nothing is left to read from.
    await expect(result.current.rows(block)).rejects.toBeInstanceOf(
      SpreadsheetError,
    );
    await act(() => result.current.loadAll(0));
  });

  it("fails the document when loading a sheet in full times out", async () => {
    const handle = fakeHandle(Promise.resolve({ sheets: [META] }));
    handle.loadAll.mockRejectedValueOnce(
      new SpreadsheetError({ kind: "timeout" }),
    );
    const { result } = renderHook(({ s }) => useSpreadsheet(s, () => handle), {
      initialProps: { s: source() },
    });
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    await act(() => result.current.loadAll(0));
    expect(result.current.state).toEqual({
      status: "failed",
      failure: { kind: "timeout" },
    });
  });

  it("keeps the document for errors that do not end the worker", async () => {
    const handle = fakeHandle(Promise.resolve({ sheets: [META] }));
    handle.rows.mockRejectedValueOnce(
      new SpreadsheetError({ kind: "unsupported" }),
    );
    handle.rows.mockRejectedValueOnce(new Error("not ours"));
    const { result } = renderHook(({ s }) => useSpreadsheet(s, () => handle), {
      initialProps: { s: source() },
    });
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    const block = {
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    };
    await act(async () => {
      await expect(result.current.rows(block)).rejects.toBeTruthy();
      await expect(result.current.rows(block)).rejects.toBeTruthy();
    });
    expect(result.current.state.status).toBe("ready");
  });
});
