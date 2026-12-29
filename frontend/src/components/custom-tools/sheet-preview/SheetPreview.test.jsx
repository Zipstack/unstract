import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { SpreadsheetError } from "@v1";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  columnName,
  MAX_MERGE_BLOCKS,
  MAX_MERGES_SHOWN,
  SheetPreview,
} from "./SheetPreview";

function sheet(overrides = {}) {
  const rowCount = overrides.rowCount ?? 300;
  const truncated = overrides.truncated ?? false;
  return {
    name: "Data",
    kind: "grid",
    hidden: false,
    rowCount,
    columnCount: 8,
    totalRows: 300,
    truncated,
    // As a first read leaves it: Load all can read more below its limit.
    loadable: truncated && rowCount < 500_000,
    merges: [],
    columnWidths: {},
    rowHeights: {},
    ...overrides,
  };
}

/** Cells named after their position, as the worker would send them. */
async function cellsOf({ rowStart, rowEnd, columnStart, columnEnd }) {
  return Array.from({ length: rowEnd - rowStart }, (_, r) =>
    Array.from(
      { length: columnEnd - columnStart },
      (_, c) => `${columnName(columnStart + c)}${rowStart + r + 1}`,
    ),
  );
}

/**
 * A fake opener: each call returns a handle whose workbook is `info`, which
 * `configure` may change by the order it was opened in.
 */
function opener(info, configure = () => undefined) {
  const handles = [];
  const open = vi.fn(() => {
    const handle = {
      info: typeof info === "function" ? info() : info,
      rows: vi.fn(cellsOf),
      loadAll: vi.fn(),
      destroy: vi.fn(),
    };
    configure(handle, handles.length);
    handles.push(handle);
    return handle;
  });
  return { open, handles };
}

const source = {
  kind: "spreadsheet",
  data: new Uint8Array([1, 2, 3]),
  format: "xlsx",
  name: "book.xlsx",
};

async function renderPreview(open, props = {}) {
  const result = render(
    <SheetPreview source={source} open={open} {...props} />,
  );
  // Let the workbook and the first blocks of cells arrive.
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
  return result;
}

class StubResizeObserver {
  observe = vi.fn();
  unobserve = vi.fn();
  disconnect = vi.fn();
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", StubResizeObserver);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(
    new DOMRect(0, 0, 320, 320),
  );
  for (const [prop, size] of [
    ["offsetHeight", 320],
    ["offsetWidth", 320],
    ["clientHeight", 320],
    ["clientWidth", 320],
  ]) {
    vi.spyOn(HTMLElement.prototype, prop, "get").mockReturnValue(size);
  }
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function scrollGrid(container, { top, left }) {
  const body = container.querySelector("section");
  await act(async () => {
    if (top !== undefined) {
      body.scrollTop = top;
    }
    if (left !== undefined) {
      body.scrollLeft = left;
    }
    fireEvent.scroll(body);
    await Promise.resolve();
  });
  await act(async () => {
    await Promise.resolve();
  });
}

describe("columnName", () => {
  it.each([
    [0, "A"],
    [25, "Z"],
    [26, "AA"],
    [701, "ZZ"],
    [702, "AAA"],
  ])("names column %i %s", (index, name) => {
    expect(columnName(index)).toBe(name);
  });
});

describe("SheetPreview", () => {
  it("opens the file once and shows its cells, fetched from the worker", async () => {
    const { open, handles } = opener(Promise.resolve({ sheets: [sheet()] }));
    await renderPreview(open);

    expect(open).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledWith(source);
    expect(screen.getByRole("table", { name: "Data" })).toBeInTheDocument();
    expect(screen.getByText("A1")).toBeInTheDocument();
    expect(screen.getByText("B2")).toBeInTheDocument();
    expect(handles[0].rows).toHaveBeenCalledWith(
      expect.objectContaining({ sheet: 0, rowStart: 0, columnStart: 0 }),
    );
  });

  it("shows a spinner while the file opens", () => {
    const { open } = opener(new Promise(() => undefined));
    render(<SheetPreview source={source} open={open} />);
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByText("Opening the spreadsheet…")).toBeInTheDocument();
  });

  it("opens on the first shown sheet and marks hidden ones", async () => {
    const { open } = opener(
      Promise.resolve({
        sheets: [
          sheet({ name: "Lookup", hidden: true }),
          sheet({ name: "Invoices" }),
          sheet({ name: "Chart1", kind: "chart", rowCount: 0, columnCount: 0 }),
        ],
      }),
    );
    await renderPreview(open);

    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      "Lookup",
      "Invoices",
      "Chart1",
    ]);
    expect(tabs[1]).toHaveAttribute("aria-selected", "true");
    expect(tabs[0]).toHaveAttribute("title", "Lookup (hidden in Excel)");
    expect(tabs[0].className).toContain("italic");

    fireEvent.click(tabs[2]);
    expect(screen.getByText("This sheet is a chart")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("moves between sheet tabs with the arrow keys, Home and End", async () => {
    const { open } = opener(
      Promise.resolve({
        sheets: [
          sheet({ name: "One" }),
          sheet({ name: "Two" }),
          sheet({ name: "Three" }),
        ],
      }),
    );
    await renderPreview(open);
    const tab = (name) => screen.getByRole("tab", { name });
    const press = (key) => fireEvent.keyDown(document.activeElement, { key });
    expect(screen.getAllByRole("tab").map((entry) => entry.tabIndex)).toEqual([
      0, -1, -1,
    ]);
    tab("One").focus();
    for (const [key, name] of [
      ["ArrowRight", "Two"],
      ["End", "Three"],
      ["ArrowRight", "One"],
      ["ArrowLeft", "Three"],
      ["Home", "One"],
    ]) {
      press(key);
      expect(tab(name)).toHaveFocus();
      expect(tab(name)).toHaveAttribute("aria-selected", "true");
      expect(tab(name).tabIndex).toBe(0);
    }
  });

  it("leaves Ctrl+PageUp/PageDown to the browser", async () => {
    const { open } = opener(
      Promise.resolve({
        sheets: [sheet({ name: "One" }), sheet({ name: "Two" })],
      }),
    );
    await renderPreview(open);
    const region = screen.getByRole("region", { name: "Sheet One" });
    // Browsers switch their own tabs with these keys, so the sheet stays.
    fireEvent.keyDown(region, { key: "PageDown", ctrlKey: true });
    expect(screen.getAllByRole("tab")[0]).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.click(screen.getByRole("tab", { name: "Two" }));
    expect(screen.getByRole("region", { name: "Sheet Two" })).toBeVisible();
  });

  it("draws a block that arrives after a scroll", async () => {
    let release = () => undefined;
    const held = new Promise((resolve) => {
      release = resolve;
    });
    const { open, handles } = opener(
      Promise.resolve({ sheets: [sheet({ rowCount: 5000 })] }),
    );
    open.mockImplementationOnce(() => {
      const handle = {
        info: Promise.resolve({ sheets: [sheet({ rowCount: 5000 })] }),
        rows: vi.fn(async (request) => {
          await held;
          return cellsOf(request);
        }),
        loadAll: vi.fn(),
        destroy: vi.fn(),
      };
      handles.push(handle);
      return handle;
    });
    const { container } = await renderPreview(open);
    const body = container.querySelector("section");
    // A small scroll stays in the first block, which is still on its way.
    await act(async () => {
      body.scrollTop = 24;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    expect(screen.queryByText("A2")).not.toBeInTheDocument();
    await act(async () => {
      release();
      await held;
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("A2")).toBeInTheDocument();
  });

  it("fetches the block holding a visible merge's text", async () => {
    // A tall merge whose first cell, row 151, is in a block out of view.
    const { open, handles } = opener(
      Promise.resolve({
        sheets: [
          sheet({
            rowCount: 5000,
            merges: [{ top: 150, left: 0, bottom: 400, right: 1 }],
          }),
        ],
      }),
    );
    const { container } = await renderPreview(open);
    await scrollGrid(container, { top: 24 * 350 });
    expect(handles[0].rows).toHaveBeenCalledWith(
      expect.objectContaining({ rowStart: 100, columnStart: 0 }),
    );
    expect(container.querySelector("[data-merge]")).toHaveTextContent("A151");
  });

  it("bounds the blocks and boxes of merges that reach the sheet's far corner", async () => {
    const rowCount = 10_000;
    const columnCount = 5_000;
    const merges = Array.from({ length: 10_000 }, (_, i) => ({
      top: Math.floor(i / 100) * 100,
      left: (i % 100) * 50,
      bottom: rowCount - 1,
      right: columnCount - 1,
    }));
    const { open, handles } = opener(
      Promise.resolve({ sheets: [sheet({ rowCount, columnCount, merges })] }),
      (handle) => {
        handle.rows = vi.fn(async () => []);
      },
    );
    const { container } = await renderPreview(open);
    await scrollGrid(container, {
      top: 24 * (rowCount - 10),
      left: 96 * (columnCount - 3),
    });
    const blocks = new Set(
      handles[0].rows.mock.calls.map(([r]) => `${r.rowStart}:${r.columnStart}`),
    );
    // The rows and the columns move in two passes, each with its own nearest.
    expect(blocks.size).toBeLessThanOrEqual(2 * MAX_MERGE_BLOCKS + 4);
    expect(
      container.querySelectorAll("[data-merge]").length,
    ).toBeLessThanOrEqual(MAX_MERGES_SHOWN);
    expect(blocks.has(`${rowCount - 100}:${columnCount - 50}`)).toBe(true);
  });

  it("drops the oldest blocks once their text passes the budget", async () => {
    // Every cell holds 1,000 characters, so each block holds 5,000,000; the
    // budget of 20,000,000 keeps four.
    const long = "x".repeat(1_000);
    const { open, handles } = opener(
      Promise.resolve({ sheets: [sheet({ rowCount: 5000, columnCount: 3 })] }),
    );
    open.mockImplementationOnce(() => {
      const handle = {
        info: Promise.resolve({
          sheets: [sheet({ rowCount: 5000, columnCount: 3 })],
        }),
        rows: vi.fn(async (request) =>
          (await cellsOf(request)).map((row) => row.map(() => long)),
        ),
        loadAll: vi.fn(),
        destroy: vi.fn(),
      };
      handles.push(handle);
      return handle;
    });
    const { container } = await renderPreview(open);
    const body = container.querySelector("section");
    const scrollToBlock = async (block) => {
      await act(async () => {
        body.scrollTop = 24 * (block * 100 + 50);
        fireEvent.scroll(body);
        await Promise.resolve();
      });
      await act(async () => {
        await Promise.resolve();
      });
    };
    for (let block = 1; block <= 4; block += 1) {
      await scrollToBlock(block);
    }
    const firstBlockReads = () =>
      handles[0].rows.mock.calls.filter(([request]) => request.rowStart === 0)
        .length;
    expect(firstBlockReads()).toBe(1);
    await scrollToBlock(0);
    expect(firstBlockReads()).toBe(2);
  });

  it("keeps to the budget when blocks arrive after later scrolls", async () => {
    const long = "x".repeat(1_000);
    let release = () => undefined;
    const held = new Promise((resolve) => {
      release = resolve;
    });
    const sheets = [sheet({ rowCount: 5000, columnCount: 3 })];
    const { open, handles } = opener(Promise.resolve({ sheets }));
    open.mockImplementationOnce(() => {
      const handle = {
        info: Promise.resolve({ sheets }),
        rows: vi.fn(async (request) => {
          await held;
          return (await cellsOf(request)).map((row) => row.map(() => long));
        }),
        loadAll: vi.fn(),
        destroy: vi.fn(),
      };
      handles.push(handle);
      return handle;
    });
    const { container } = await renderPreview(open);
    const body = container.querySelector("section");
    const scrollToBlock = async (block) => {
      await act(async () => {
        body.scrollTop = 24 * (block * 100 + 50);
        fireEvent.scroll(body);
        await Promise.resolve();
      });
    };
    // Every read is still on its way when the next scroll starts its own.
    for (let block = 1; block <= 4; block += 1) {
      await scrollToBlock(block);
    }
    await act(async () => {
      release();
      await held;
      for (let i = 0; i < 10; i += 1) {
        await Promise.resolve();
      }
    });
    const firstBlockReads = () =>
      handles[0].rows.mock.calls.filter(([request]) => request.rowStart === 0)
        .length;
    await scrollToBlock(0);
    expect(firstBlockReads()).toBe(2);
  });

  it("says so for an empty sheet", async () => {
    const { open } = opener(
      Promise.resolve({ sheets: [sheet({ rowCount: 0, columnCount: 0 })] }),
    );
    await renderPreview(open);
    expect(screen.getByText("This sheet is empty")).toBeInTheDocument();
  });

  it("draws a merged cell over the cells it spans", async () => {
    const { open } = opener(
      Promise.resolve({
        sheets: [sheet({ merges: [{ top: 0, left: 0, bottom: 0, right: 1 }] })],
      }),
    );
    const { container } = await renderPreview(open);
    const merge = container.querySelector("[data-merge]");
    expect(merge).toHaveTextContent("A1");
    expect(merge).toHaveStyle({ width: "192px", height: "24px" });
  });

  it("offers to load all rows of a cut-short sheet", async () => {
    const short = sheet({
      rowCount: 10_000,
      totalRows: 25_001,
      truncated: true,
    });
    const full = sheet({ rowCount: 25_001, totalRows: 25_001 });
    const { open, handles } = opener(Promise.resolve({ sheets: [short] }));
    await renderPreview(open);

    expect(
      screen.getByText(
        `Showing the first ${(10_000).toLocaleString()} of ${(25_001).toLocaleString()} rows`,
      ),
    ).toBeInTheDocument();
    handles[0].loadAll.mockResolvedValue(full);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Load all rows" }));
    });

    expect(handles[0].loadAll).toHaveBeenCalledWith(0);
    expect(
      screen.queryByText(
        `Showing the first ${(10_000).toLocaleString()} of ${(25_001).toLocaleString()} rows`,
      ),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveAttribute("aria-rowcount", "25001");
  });

  it("says a sheet may have more rows when its size is unknown", async () => {
    const { open } = opener(
      Promise.resolve({
        sheets: [sheet({ rowCount: 10_000, totalRows: null, truncated: true })],
      }),
    );
    await renderPreview(open);
    expect(
      screen.getByText(`Showing the first ${(10_000).toLocaleString()} rows`),
    ).toBeInTheDocument();
    expect(
      screen.getByText("The sheet may have more rows than were read."),
    ).toBeInTheDocument();
  });

  it.each([
    ["failed", "The rest of this sheet couldn't be read."],
    ["timeout", "Loading all rows took too long."],
  ])("keeps the cells when Load all fails with %s", async (kind, text) => {
    const short = sheet({
      rowCount: 10_000,
      totalRows: 25_001,
      truncated: true,
    });
    const { open, handles } = opener(Promise.resolve({ sheets: [short] }));
    await renderPreview(open);
    handles[0].loadAll.mockRejectedValue(
      new SpreadsheetError(
        kind === "timeout" ? { kind } : { kind, message: "x" },
      ),
    );
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Load all rows" }));
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Load all rows" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
    // A timeout ends the worker, so the file is opened again behind it.
    expect(open).toHaveBeenCalledTimes(kind === "timeout" ? 2 : 1);
    if (kind === "timeout") {
      // Rows not yet read come from the new worker.
      const body = document.querySelector("section");
      await act(async () => {
        body.scrollTop = 24 * 3000;
        fireEvent.scroll(body);
        await Promise.resolve();
      });
      expect(handles[1].rows).toHaveBeenCalledWith(
        expect.objectContaining({ rowStart: 3000 }),
      );
      expect(handles[0].rows).not.toHaveBeenCalledWith(
        expect.objectContaining({ rowStart: 3000 }),
      );
    }
  });

  it("keeps the scroll position through Load all, and focuses the rows", async () => {
    const short = sheet({
      rowCount: 10_000,
      totalRows: 20_000,
      truncated: true,
    });
    const { open, handles } = opener(Promise.resolve({ sheets: [short] }));
    const { container } = await renderPreview(open);
    const body = container.querySelector("section");
    await act(async () => {
      body.scrollTop = 24 * 5000;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    handles[0].loadAll.mockResolvedValue(
      sheet({ rowCount: 20_000, totalRows: 20_000 }),
    );
    handles[0].rows.mockClear();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Load all rows" }));
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(container.querySelector("section")).toBe(body);
    expect(body.scrollTop).toBe(24 * 5000);
    expect(document.activeElement).toBe(body);
    expect(handles[0].rows).toHaveBeenCalledWith(
      expect.objectContaining({ rowStart: 5000 }),
    );
  });

  it("offers Load all for a sheet whose cells start past the rows read", async () => {
    const { open, handles } = opener(
      Promise.resolve({
        sheets: [sheet({ rowCount: 0, totalRows: null, truncated: true })],
      }),
    );
    await renderPreview(open);
    expect(
      screen.getByText("No cells in the rows read so far"),
    ).toBeInTheDocument();
    expect(screen.queryByText("This sheet is empty")).not.toBeInTheDocument();
    handles[0].loadAll.mockResolvedValue(sheet({ rowCount: 3 }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Load all rows" }));
    });
    expect(handles[0].loadAll).toHaveBeenCalledWith(0);
  });

  it("keeps a merge's text in the table once its first column scrolls away", async () => {
    const { open } = opener(
      Promise.resolve({
        sheets: [
          sheet({
            columnCount: 120,
            merges: [{ top: 0, left: 0, bottom: 0, right: 119 }],
          }),
        ],
      }),
    );
    const { container } = await renderPreview(open);
    await scrollGrid(container, { left: 96 * 80 });
    const table = screen.getByRole("table");
    const anchor = within(table).getByText("A1");
    expect(anchor.tagName).toBe("TD");
    expect(anchor).toHaveAttribute("aria-colindex", "1");
    expect(anchor.closest("tr")).toHaveAttribute("aria-rowindex", "1");
    expect(anchor.closest("tr").querySelector("td")).toBe(anchor);
  });

  it("keeps the table in row and column order with merges scrolled away", async () => {
    // Two tall merges starting on row 1, both in view below row 190.
    const { open } = opener(
      Promise.resolve({
        sheets: [
          sheet({
            rowCount: 5000,
            merges: [
              { top: 0, left: 0, bottom: 400, right: 0 },
              { top: 0, left: 1, bottom: 400, right: 1 },
            ],
          }),
        ],
      }),
    );
    const { container } = await renderPreview(open);
    await scrollGrid(container, { top: 24 * 190 });
    const rows = [...container.querySelectorAll("tr")].map((row) =>
      Number(row.getAttribute("aria-rowindex")),
    );
    expect(rows[0]).toBe(1);
    expect(rows).toEqual([...new Set(rows)].sort((x, y) => x - y));
    for (const row of container.querySelectorAll("tr")) {
      const columns = [...row.querySelectorAll("td")].map((td) =>
        Number(td.getAttribute("aria-colindex")),
      );
      expect(columns).toEqual([...new Set(columns)].sort((x, y) => x - y));
    }
    expect(
      [...container.querySelector("tr").querySelectorAll("td")].map(
        (td) => td.textContent,
      ),
    ).toEqual(["A1", "B1"]);
  });

  it("keeps a tall merge's text in the table once its first row scrolls away", async () => {
    const { open } = opener(
      Promise.resolve({
        sheets: [
          sheet({
            rowCount: 5000,
            merges: [{ top: 150, left: 0, bottom: 400, right: 1 }],
          }),
        ],
      }),
    );
    const { container } = await renderPreview(open);
    await scrollGrid(container, { top: 24 * 350 });
    const anchor = within(screen.getByRole("table")).getByText("A151");
    expect(anchor.closest("tr")).toHaveAttribute("aria-rowindex", "151");
  });

  it("says when rows past the Load all limit can't be read", async () => {
    // What a Load all leaves for a sheet that claims rows past the limit.
    const { open } = opener(
      Promise.resolve({
        sheets: [
          sheet({
            rowCount: 20_000,
            totalRows: null,
            truncated: true,
            loadable: false,
          }),
        ],
      }),
    );
    await renderPreview(open);
    expect(
      screen.getByText(
        `This sheet may have rows past row ${(500_000).toLocaleString()}, which can't be previewed.`,
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Load all rows" }),
    ).not.toBeInTheDocument();
  });

  it("keeps every block the cells in view need, past the budget", async () => {
    // Cells of 2,000 characters make each block 10,000,000; a view across a
    // row and a column boundary needs four, twice the budget.
    const filler = ".".repeat(1_999);
    const { open, handles } = opener(
      Promise.resolve({
        sheets: [sheet({ rowCount: 5000, columnCount: 120 })],
      }),
    );
    open.mockImplementationOnce(() => {
      const handle = {
        info: Promise.resolve({
          sheets: [sheet({ rowCount: 5000, columnCount: 120 })],
        }),
        rows: vi.fn(async (request) =>
          (await cellsOf(request)).map((row) =>
            row.map((text) => text + filler),
          ),
        ),
        loadAll: vi.fn(),
        destroy: vi.fn(),
      };
      handles.push(handle);
      return handle;
    });
    const { container } = await renderPreview(open);
    await scrollGrid(container, { top: 24 * 95, left: 96 * 48 });
    const blocks = new Set(
      handles[0].rows.mock.calls.map(
        ([request]) => `${request.rowStart}:${request.columnStart}`,
      ),
    );
    expect(blocks).toEqual(new Set(["0:0", "0:50", "100:0", "100:50"]));
    expect(screen.getByText(/^AW96\./)).toBeInTheDocument();
    expect(screen.getByText(/^AY101\./)).toBeInTheDocument();
  });

  it.each([
    [
      "rows",
      { rowCount: 600, totalRows: 900, truncated: true, loadable: false },
      "Showing the first 600 of 900 rows",
    ],
    ["columns", {}, "Showing the first 8 columns"],
  ])("says when %s too large to preview are left out", async (_, meta, title) => {
    const { open } = opener(
      Promise.resolve({ sheets: [sheet({ ...meta, sizeLimited: true })] }),
    );
    await renderPreview(open);
    expect(screen.getByText(title)).toBeInTheDocument();
    expect(
      screen.getByText("The rest of this sheet is too large to preview."),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Load all rows" }),
    ).not.toBeInTheDocument();
  });

  it.each([
    [1, "1 more sheet not shown"],
    [1_200, `${(1_200).toLocaleString()} more sheets not shown`],
  ])("says when %i sheets are left out", async (omittedSheets, text) => {
    const { open } = opener(
      Promise.resolve({ sheets: [sheet()], omittedSheets }),
    );
    await renderPreview(open);
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("offers no load-all past the limit", async () => {
    const { open } = opener(
      Promise.resolve({
        sheets: [
          sheet({ rowCount: 500_000, totalRows: 900_000, truncated: true }),
        ],
      }),
    );
    await renderPreview(open);
    expect(
      screen.getByText(
        `Sheets longer than ${(500_000).toLocaleString()} rows can't be previewed in full.`,
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Load all rows" }),
    ).not.toBeInTheDocument();
  });

  it.each([
    [{ kind: "encrypted" }, "This spreadsheet is password-protected"],
    [
      { kind: "too-large", limit: "file" },
      "Files over 30 MB can't be previewed.",
    ],
    [
      { kind: "too-large", limit: "unpacked" },
      "It unpacks to more than 100 MB, which is too much to preview.",
    ],
    [{ kind: "unsupported" }, "This file can't be previewed"],
  ])("explains a %o failure, with no retry", async (failure, text) => {
    const { open } = opener(() =>
      Promise.reject(new SpreadsheetError(failure)),
    );
    await renderPreview(open);
    expect(screen.getByRole("alert")).toHaveTextContent(text);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The Raw View tab shows the extracted text.",
    );
    expect(
      screen.queryByRole("button", { name: "Try again" }),
    ).not.toBeInTheDocument();
  });

  it("retries a file that timed out", async () => {
    let attempt = 0;
    const { open } = opener(() => {
      attempt += 1;
      return attempt === 1
        ? Promise.reject(new SpreadsheetError({ kind: "timeout" }))
        : Promise.resolve({ sheets: [sheet()] });
    });
    await renderPreview(open);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The spreadsheet took too long to open",
    );

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(open).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("fails the preview when the worker dies reading cells", async () => {
    const { open, handles } = opener(Promise.resolve({ sheets: [sheet()] }));
    open.mockImplementationOnce(() => {
      const handle = {
        info: Promise.resolve({ sheets: [sheet()] }),
        rows: vi.fn(() =>
          Promise.reject(
            new SpreadsheetError({
              kind: "failed",
              message: "Worker crashed.",
            }),
          ),
        ),
        loadAll: vi.fn(),
        destroy: vi.fn(),
      };
      handles.push(handle);
      return handle;
    });
    await renderPreview(open);
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Worker crashed.");
  });

  it("stops the worker on unmount", async () => {
    const { open, handles } = opener(Promise.resolve({ sheets: [sheet()] }));
    const { unmount } = await renderPreview(open);
    unmount();
    expect(handles[0].destroy).toHaveBeenCalledTimes(1);
  });

  it("opens nothing without a source", () => {
    const { open } = opener(Promise.resolve({ sheets: [sheet()] }));
    render(<SheetPreview source={null} open={open} />);
    expect(open).not.toHaveBeenCalled();
  });
});

describe("SheetPreview Load all", () => {
  const cutShort = (name) =>
    sheet({ name, rowCount: 10_000, totalRows: 25_001, truncated: true });
  const full = (name) =>
    sheet({ name, rowCount: 25_001, totalRows: 25_001, loadable: false });
  const ended = (kind) => new SpreadsheetError({ kind });
  const workbook = () =>
    Promise.resolve({ sheets: [cutShort("Data"), cutShort("Other")] });
  const loadButton = () =>
    screen.getByRole("button", { name: "Load all rows" });
  const settle = async () => {
    for (let i = 0; i < 6; i += 1) {
      await act(async () => {
        await Promise.resolve();
      });
    }
  };
  const click = async (element) => {
    await act(async () => {
      fireEvent.click(element);
    });
    await settle();
  };
  const showSheet = (name) => click(screen.getByRole("tab", { name }));
  const rowCount = () =>
    screen.getByRole("table").getAttribute("aria-rowcount");

  function held() {
    let resolve;
    let reject;
    const promise = new Promise((yes, no) => {
      resolve = yes;
      reject = no;
    });
    return { promise, resolve, reject };
  }

  it("loads again a sheet loaded in full when Load all on another times out", async () => {
    const { open, handles } = opener(workbook, (handle, n) => {
      if (n === 0) {
        handle.loadAll.mockImplementation(async (index) => {
          if (index === 0) {
            return full("Data");
          }
          throw ended("timeout");
        });
      } else {
        handle.loadAll.mockResolvedValue(full("Data"));
      }
    });
    await renderPreview(open);
    await click(loadButton());
    expect(rowCount()).toBe("25001");
    await showSheet("Other");
    await click(loadButton());
    expect(screen.getByText("Loading all rows took too long.")).toBeTruthy();
    await showSheet("Data");
    expect(handles[1].loadAll).toHaveBeenCalledWith(0);
    expect(rowCount()).toBe("25001");
  });

  it("says which sheet could not be loaded again after the viewer restarted", async () => {
    const { open } = opener(workbook, (handle, n) => {
      handle.loadAll.mockImplementation(async (index) => {
        if (n === 0 && index === 0) {
          return full("Data");
        }
        throw n === 0
          ? ended("timeout")
          : new SpreadsheetError({ kind: "failed", message: "x" });
      });
    });
    await renderPreview(open);
    await click(loadButton());
    await showSheet("Other");
    await click(loadButton());
    await showSheet("Data");
    expect(
      screen.getByText("The rest of this sheet couldn't be read."),
    ).toBeTruthy();
    expect(rowCount()).toBe("10000");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps a sheet's Load all busy across a sheet switch, and sends it once", async () => {
    const data = held();
    const { open, handles } = opener(workbook, (handle) => {
      handle.loadAll.mockReturnValue(data.promise);
    });
    await renderPreview(open);
    await click(loadButton());
    await showSheet("Other");
    await showSheet("Data");
    const busy = screen.getByRole("button", { name: "Loading all rows…" });
    expect(busy).toBeDisabled();
    await click(busy);
    expect(handles[0].loadAll).toHaveBeenCalledTimes(1);
    await act(async () => data.resolve(full("Data")));
    await settle();
    expect(rowCount()).toBe("25001");
  });

  it("keeps each sheet's Load all, and sends one that was waiting to the new worker", async () => {
    const data = held();
    const other = held();
    const { open, handles } = opener(workbook, (handle, n) => {
      if (n === 0) {
        handle.loadAll.mockImplementation((index) =>
          index === 0 ? data.promise : other.promise,
        );
      } else {
        handle.loadAll.mockResolvedValue(full("Other"));
      }
    });
    await renderPreview(open);
    await click(loadButton());
    await showSheet("Other");
    expect(loadButton()).not.toBeDisabled();
    await click(loadButton());
    expect(handles[0].loadAll).toHaveBeenCalledWith(1);
    await act(async () => {
      data.reject(ended("timeout"));
      other.reject(ended("stopped"));
    });
    await settle();
    expect(handles[1].loadAll).toHaveBeenCalledWith(1);
    expect(rowCount()).toBe("25001");
    await showSheet("Data");
    expect(screen.getByText("Loading all rows took too long.")).toBeTruthy();
  });

  it("opens the file again when the worker crashes during Load all", async () => {
    const { open, handles } = opener(workbook, (handle, n) => {
      if (n === 0) {
        handle.loadAll.mockRejectedValue(ended("stopped"));
      } else {
        handle.loadAll.mockResolvedValue(full("Data"));
      }
    });
    await renderPreview(open);
    await click(loadButton());
    expect(handles[1].loadAll).toHaveBeenCalledWith(0);
    expect(rowCount()).toBe("25001");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("fails the preview when the file can't be opened again", async () => {
    let attempt = 0;
    const { open, handles } = opener(() => {
      attempt += 1;
      return attempt === 1 ? workbook() : Promise.reject(ended("timeout"));
    });
    await renderPreview(open);
    handles[0].loadAll.mockRejectedValue(ended("timeout"));
    await click(loadButton());
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The spreadsheet took too long to open",
    );
  });

  it("reads each block once after Load all, however often the grid scrolls", async () => {
    const { open, handles } = opener(workbook, (handle) =>
      handle.loadAll.mockResolvedValue(full("Data")),
    );
    const { container } = await renderPreview(open);
    await click(loadButton());
    handles[0].rows.mockClear();
    await scrollGrid(container, { top: 24 });
    await scrollGrid(container, { top: 48 });
    expect(handles[0].rows).not.toHaveBeenCalled();
  });

  it("leaves focus where it is if it moved away during Load all", async () => {
    const data = held();
    const { open } = opener(workbook, (handle) =>
      handle.loadAll.mockReturnValue(data.promise),
    );
    render(
      <>
        <input aria-label="Notes" />
        <SheetPreview source={source} open={open} />
      </>,
    );
    await settle();
    await click(loadButton());
    const field = screen.getByRole("textbox", { name: "Notes" });
    field.focus();
    await act(async () => data.resolve(full("Data")));
    await settle();
    expect(document.activeElement).toBe(field);
  });

  it("moves focus to the notice when Load all fails", async () => {
    const { open } = opener(workbook, (handle) =>
      handle.loadAll.mockRejectedValue(
        new SpreadsheetError({ kind: "failed", message: "x" }),
      ),
    );
    await renderPreview(open);
    loadButton().focus();
    await click(loadButton());
    expect(document.activeElement).toBe(
      screen
        .getByText("The rest of this sheet couldn't be read.")
        .closest("output"),
    );
  });

  it("moves focus to the rows of a sheet that had none before Load all", async () => {
    const empty = sheet({ rowCount: 0, totalRows: null, truncated: true });
    const { open } = opener(Promise.resolve({ sheets: [empty] }), (handle) =>
      handle.loadAll.mockResolvedValue(sheet({ rowCount: 300 })),
    );
    const { container } = await renderPreview(open);
    loadButton().focus();
    await click(loadButton());
    expect(document.activeElement).toBe(container.querySelector("section"));
  });
});
