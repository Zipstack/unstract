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
  loadable: true,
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

  it("passes on how many sheets the workbook left out", async () => {
    const handle = fakeHandle(
      Promise.resolve({ sheets: [META], omittedSheets: 4 }),
    );
    const opened = source();
    const { result } = renderHook(() => useSpreadsheet(opened, () => handle));
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    expect(result.current.omittedSheets).toBe(4);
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

  it("reopens the file when Load all times out, keeping the document", async () => {
    const first = fakeHandle(Promise.resolve({ sheets: [META] }));
    const second = fakeHandle(Promise.resolve({ sheets: [META] }));
    first.loadAll.mockRejectedValue(new SpreadsheetError({ kind: "timeout" }));
    // A read queued behind the load fails with it, and must not end the
    // document once the worker is replaced.
    first.rows.mockRejectedValue(new SpreadsheetError({ kind: "timeout" }));
    const open = vi.fn().mockReturnValueOnce(first).mockReturnValueOnce(second);
    const { result, unmount } = renderHook(({ s }) => useSpreadsheet(s, open), {
      initialProps: { s: source() },
    });
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    const stale = result.current.rows;
    const block = {
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    };
    let failures: unknown[] = [];
    await act(async () => {
      failures = await Promise.all([
        result.current.loadAll(0),
        result.current.loadAll(0),
      ]);
      await expect(stale(block)).rejects.toBeInstanceOf(SpreadsheetError);
    });
    expect(failures).toEqual([{ kind: "timeout" }, { kind: "timeout" }]);
    // Opened once more, however many loads the timeout failed.
    expect(open).toHaveBeenCalledTimes(2);
    expect(result.current.state).toEqual({ status: "ready", sheets: [META] });
    expect(await result.current.rows(block)).toEqual([["a"]]);
    expect(second.rows).toHaveBeenCalled();
    unmount();
    expect(second.destroy).toHaveBeenCalled();
  });

  it("keeps the document when Load all fails without ending the worker", async () => {
    const handle = fakeHandle(Promise.resolve({ sheets: [META] }));
    const failure = { kind: "failed", message: "unreadable" } as const;
    handle.loadAll.mockRejectedValueOnce(new SpreadsheetError(failure));
    const open = vi.fn(() => handle);
    const { result } = renderHook(({ s }) => useSpreadsheet(s, open), {
      initialProps: { s: source() },
    });
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    let reply: unknown;
    await act(async () => {
      reply = await result.current.loadAll(0);
    });
    expect(reply).toEqual(failure);
    expect(result.current.state).toEqual({ status: "ready", sheets: [META] });
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("updates only the sheet that was loaded in full", async () => {
    const other = { ...META, name: "Other" };
    const handle = fakeHandle(Promise.resolve({ sheets: [META, other] }));
    handle.loadAll.mockResolvedValueOnce({
      ...other,
      rowCount: 50,
      truncated: false,
    });
    const { result } = renderHook(({ s }) => useSpreadsheet(s, () => handle), {
      initialProps: { s: source() },
    });
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    await act(() => result.current.loadAll(1));
    expect(handle.loadAll).toHaveBeenCalledWith(1);
    expect(result.current.state).toEqual({
      status: "ready",
      sheets: [META, { ...other, rowCount: 50, truncated: false }],
    });
  });

  it("opens a new file when the source changes", async () => {
    const first = fakeHandle(Promise.resolve({ sheets: [META] }));
    const other = { ...META, name: "Other" };
    const second = fakeHandle(Promise.resolve({ sheets: [other] }));
    const open = vi.fn().mockReturnValueOnce(first).mockReturnValueOnce(second);
    const { result, rerender } = renderHook(
      ({ s }) => useSpreadsheet(s, open),
      { initialProps: { s: source() } },
    );
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    rerender({
      s: { kind: "spreadsheet", data: new Uint8Array([9]), format: "xlsx" },
    });
    await waitFor(() =>
      expect(result.current.state).toEqual({
        status: "ready",
        sheets: [other],
      }),
    );
    expect(first.destroy).toHaveBeenCalled();
  });

  it("fails the document when a read finds the worker failed", async () => {
    const handle = fakeHandle(Promise.resolve({ sheets: [META] }));
    const failure = { kind: "failed", message: "stopped" } as const;
    handle.rows.mockRejectedValueOnce(new SpreadsheetError(failure));
    const { result } = renderHook(({ s }) => useSpreadsheet(s, () => handle), {
      initialProps: { s: source() },
    });
    await waitFor(() => expect(result.current.state.status).toBe("ready"));
    await act(async () => {
      await expect(
        result.current.rows({
          sheet: 0,
          rowStart: 0,
          rowEnd: 1,
          columnStart: 0,
          columnEnd: 1,
        }),
      ).rejects.toBeInstanceOf(SpreadsheetError);
    });
    expect(result.current.state).toEqual({ status: "failed", failure });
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

describe("useSpreadsheet after the viewer restarts", () => {
  const OTHER: SheetMeta = { ...META, name: "Other" };
  const full = (meta: SheetMeta): SheetMeta => ({
    ...meta,
    rowCount: 50,
    truncated: false,
    loadable: false,
  });
  const ended = (kind: "timeout" | "stopped") => new SpreadsheetError({ kind });

  /** Opens two cut-short sheets on `first`, then `next` in turn. */
  async function openWith(
    first: ReturnType<typeof fakeHandle>,
    ...next: ReturnType<typeof fakeHandle>[]
  ) {
    const open = vi.fn().mockReturnValueOnce(first);
    for (const handle of next) {
      open.mockReturnValueOnce(handle);
    }
    const hook = renderHook(({ s }) => useSpreadsheet(s, open), {
      initialProps: { s: source() },
    });
    await waitFor(() => expect(hook.result.current.state.status).toBe("ready"));
    return { ...hook, open };
  }
  const workbook = () => fakeHandle(Promise.resolve({ sheets: [META, OTHER] }));
  const sheetsOf = (state: { status: string; sheets?: unknown }) =>
    state.status === "ready" ? state.sheets : state;

  it("loads again the sheets loaded in full when Load all on another times out", async () => {
    const first = workbook();
    const second = workbook();
    first.loadAll.mockResolvedValueOnce(full(META));
    first.loadAll.mockRejectedValueOnce(ended("timeout"));
    second.loadAll.mockResolvedValueOnce(full(META));
    const { result } = await openWith(first, second);
    await act(() => result.current.loadAll(0));
    let reply: unknown;
    await act(async () => {
      reply = await result.current.loadAll(1);
    });
    expect(reply).toEqual({ kind: "timeout" });
    expect(second.loadAll).toHaveBeenCalledWith(0);
    expect(second.loadAll).not.toHaveBeenCalledWith(1);
    await waitFor(() =>
      expect(sheetsOf(result.current.state)).toEqual([full(META), OTHER]),
    );
    await result.current.rows({
      sheet: 0,
      rowStart: 40,
      rowEnd: 50,
      columnStart: 0,
      columnEnd: 1,
    });
    expect(second.rows).toHaveBeenCalled();
  });

  it("says which sheet could not be loaded again, and keeps the preview", async () => {
    const first = workbook();
    const second = workbook();
    first.loadAll.mockResolvedValueOnce(full(META));
    first.loadAll.mockRejectedValueOnce(ended("timeout"));
    second.loadAll.mockRejectedValueOnce(
      new SpreadsheetError({ kind: "failed", message: "x" }),
    );
    const { result } = await openWith(first, second);
    await act(() => result.current.loadAll(0));
    await act(() => result.current.loadAll(1));
    await waitFor(() =>
      expect(result.current.loadFailures).toEqual(new Map([[0, "failed"]])),
    );
    expect(sheetsOf(result.current.state)).toEqual([META, OTHER]);
  });

  it("opens once more, loading nothing, when loading again times out too", async () => {
    const first = workbook();
    const second = workbook();
    const third = workbook();
    first.loadAll.mockResolvedValueOnce(full(META));
    first.loadAll.mockRejectedValueOnce(ended("timeout"));
    second.loadAll.mockRejectedValueOnce(ended("timeout"));
    const { result, open } = await openWith(first, second, third);
    await act(() => result.current.loadAll(0));
    await act(() => result.current.loadAll(1));
    await waitFor(() =>
      expect(result.current.loadFailures).toEqual(new Map([[0, "timeout"]])),
    );
    expect(open).toHaveBeenCalledTimes(3);
    expect(third.loadAll).not.toHaveBeenCalled();
    expect(sheetsOf(result.current.state)).toEqual([META, OTHER]);
    await result.current.rows({
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    });
    expect(third.rows).toHaveBeenCalled();
  });

  it("sends a Load all that was only waiting to the new worker", async () => {
    const first = workbook();
    const second = workbook();
    first.loadAll.mockRejectedValueOnce(ended("timeout"));
    first.loadAll.mockRejectedValueOnce(ended("stopped"));
    second.loadAll.mockResolvedValueOnce(full(OTHER));
    const { result } = await openWith(first, second);
    let replies: unknown[] = [];
    await act(async () => {
      replies = await Promise.all([
        result.current.loadAll(0),
        result.current.loadAll(1),
      ]);
    });
    expect(replies).toEqual([{ kind: "timeout" }, null]);
    expect(second.loadAll).toHaveBeenCalledWith(1);
    expect(sheetsOf(result.current.state)).toEqual([META, full(OTHER)]);
  });

  it("opens the file again when the worker crashes during Load all", async () => {
    const first = workbook();
    const second = workbook();
    first.loadAll.mockRejectedValueOnce(ended("stopped"));
    second.loadAll.mockResolvedValueOnce(full(META));
    // A read in flight when the worker crashed.
    first.rows.mockRejectedValueOnce(ended("stopped"));
    const { result } = await openWith(first, second);
    const block = {
      sheet: 0,
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    };
    let reply: unknown;
    await act(async () => {
      const loading = result.current.loadAll(0);
      await expect(result.current.rows(block)).rejects.toBeTruthy();
      reply = await loading;
    });
    expect(reply).toBeNull();
    expect(sheetsOf(result.current.state)).toEqual([full(META), OTHER]);
    await result.current.rows(block);
    expect(second.rows).toHaveBeenCalled();
  });

  it("gives up on a Load all the restarted worker stops again", async () => {
    const first = workbook();
    const second = workbook();
    const third = workbook();
    first.loadAll.mockRejectedValueOnce(ended("stopped"));
    second.loadAll.mockRejectedValueOnce(ended("stopped"));
    const { result, open } = await openWith(first, second, third);
    let reply: unknown;
    await act(async () => {
      reply = await result.current.loadAll(0);
    });
    expect(reply).toEqual({ kind: "stopped" });
    expect(result.current.state.status).toBe("ready");
    await waitFor(() => expect(open).toHaveBeenCalledTimes(3));
  });

  it("fails the document when the file can't be opened again", async () => {
    const first = workbook();
    const second = fakeHandle(Promise.reject(ended("timeout")));
    first.loadAll.mockRejectedValueOnce(ended("timeout"));
    const { result } = await openWith(first, second);
    await act(() => result.current.loadAll(0));
    await waitFor(() =>
      expect(result.current.state).toEqual({
        status: "failed",
        failure: { kind: "timeout" },
      }),
    );
    await expect(
      result.current.rows({
        sheet: 0,
        rowStart: 0,
        rowEnd: 1,
        columnStart: 0,
        columnEnd: 1,
      }),
    ).rejects.toBeInstanceOf(SpreadsheetError);
  });

  it("fails the document when a read finds the worker stopped", async () => {
    const first = workbook();
    first.rows.mockRejectedValueOnce(ended("stopped"));
    const { result } = await openWith(first);
    await act(async () => {
      await expect(
        result.current.rows({
          sheet: 0,
          rowStart: 0,
          rowEnd: 1,
          columnStart: 0,
          columnEnd: 1,
        }),
      ).rejects.toBeTruthy();
    });
    expect(result.current.state).toEqual({
      status: "failed",
      failure: { kind: "stopped" },
    });
  });
});
