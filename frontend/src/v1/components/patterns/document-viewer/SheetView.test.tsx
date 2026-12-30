import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { parseWorkbook } from "@v1/lib/spreadsheet/parseWorkbook";
import type { SheetMeta, SpreadsheetFailure } from "@v1/lib/spreadsheet/types";
import {
  expectNoA11yViolations,
  installResizeObserver,
  stubLayout,
} from "@v1/test";
import { sampleWorkbook, workbookBytes } from "@v1/test/fixtures/spreadsheets";
import { createRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { PdfPageListHandle } from "./PdfPageList";
import {
  BLOCK_COLUMNS,
  BLOCK_ROWS,
  columnName,
  MAX_CACHED_CHARS,
  MAX_MERGE_BLOCKS,
  MAX_MERGES_SHOWN,
  SheetView,
} from "./SheetView";

function scrollBody(container: HTMLElement): HTMLElement {
  const body = container.querySelector("section");
  if (!body) {
    throw new Error("no scroll body");
  }
  return body;
}

function sheet(overrides: Partial<SheetMeta> = {}): SheetMeta {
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
const readBlock = vi.fn(
  async ({
    rowStart,
    rowEnd,
    columnStart,
    columnEnd,
  }: {
    rowStart: number;
    rowEnd: number;
    columnStart: number;
    columnEnd: number;
  }) =>
    Array.from({ length: rowEnd - rowStart }, (_, r) =>
      Array.from(
        { length: columnEnd - columnStart },
        (_, c) => `${columnName(columnStart + c)}${rowStart + r + 1}`,
      ),
    ),
);

async function renderSheets(
  sheets: readonly SheetMeta[],
  props: Partial<Parameters<typeof SheetView>[0]> = {},
) {
  const onLoadAll = vi.fn(
    async (_sheet: number): Promise<SpreadsheetFailure | null> => null,
  );
  const onKeyDown = vi.fn();
  const ref = createRef<PdfPageListHandle>();
  const result = render(
    <SheetView
      ref={ref}
      sheets={sheets}
      readBlock={readBlock}
      onLoadAll={onLoadAll}
      onKeyDown={onKeyDown}
      {...props}
    />,
  );
  await act(async () => {
    await Promise.resolve();
  });
  return { ...result, onLoadAll, onKeyDown, ref };
}

beforeEach(() => {
  readBlock.mockClear();
  installResizeObserver();
  stubLayout();
});

describe("columnName", () => {
  it("names columns as Excel does", () => {
    expect(
      [0, 1, 25, 26, 27, 51, 52, 701, 702, 16_383].map(columnName),
    ).toEqual(["A", "B", "Z", "AA", "AB", "AZ", "BA", "ZZ", "AAA", "XFD"]);
  });
});

describe("SheetView", () => {
  it("shows the cells in view, with column letters and row numbers", async () => {
    await renderSheets([sheet()]);
    const table = screen.getByRole("table", { name: "Data" });
    expect(table.getAttribute("aria-rowcount")).toBe("300");
    expect(table.getAttribute("aria-colcount")).toBe("8");
    expect(within(table).getByText("A1")).toBeTruthy();
    expect(within(table).getByText("C2")).toBeTruthy();
    expect(screen.getByText("D")).toBeTruthy();
    expect(screen.getAllByText("1").length).toBeGreaterThan(0);
    const firstRow = within(table).getAllByRole("row")[0];
    expect(firstRow.getAttribute("aria-rowindex")).toBe("1");
    expect(
      within(firstRow).getAllByRole("cell")[0].getAttribute("aria-colindex"),
    ).toBe("1");
  });

  it("fetches each block once, in block-sized windows", async () => {
    const { rerender, onLoadAll } = await renderSheets([sheet()]);
    expect(readBlock).toHaveBeenCalledWith({
      sheet: 0,
      rowStart: 0,
      rowEnd: BLOCK_ROWS,
      columnStart: 0,
      columnEnd: BLOCK_COLUMNS,
    });
    const calls = readBlock.mock.calls.length;
    rerender(
      <SheetView
        sheets={[sheet()]}
        readBlock={readBlock}
        onLoadAll={onLoadAll}
      />,
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(readBlock.mock.calls.length).toBe(calls);
  });

  it("fetches the blocks a scroll brings into view", async () => {
    const { container } = await renderSheets([sheet({ rowCount: 5000 })]);
    const body = container.querySelector("section");
    if (!body) {
      throw new Error("no scroll body");
    }
    await act(async () => {
      body.scrollTop = 3000;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    expect(readBlock).toHaveBeenCalledWith(
      expect.objectContaining({ rowStart: BLOCK_ROWS, rowEnd: 2 * BLOCK_ROWS }),
    );
  });

  it("draws a block that arrives after a scroll", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const slow = vi.fn(async (request: Parameters<typeof readBlock>[0]) => {
      await held;
      return readBlock(request);
    });
    const { container } = await renderSheets([sheet({ rowCount: 5000 })], {
      readBlock: slow,
    });
    const body = container.querySelector("section");
    if (!body) {
      throw new Error("no scroll body");
    }
    // A small scroll stays in the first block, which is still on its way.
    await act(async () => {
      body.scrollTop = 24;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    expect(screen.queryByText("A2")).toBeNull();
    await act(async () => {
      release();
      await held;
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("A2")).toBeTruthy();
  });

  it("fetches the block holding a visible merge's text", async () => {
    // A tall merge whose first cell, row 151, is in a block out of view.
    const { container } = await renderSheets([
      sheet({
        rowCount: 5000,
        merges: [{ top: 150, left: 0, bottom: 400, right: 1 }],
      }),
    ]);
    const body = container.querySelector("section");
    if (!body) {
      throw new Error("no scroll body");
    }
    await act(async () => {
      body.scrollTop = 24 * 350;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(readBlock).toHaveBeenCalledWith(
      expect.objectContaining({ rowStart: BLOCK_ROWS, columnStart: 0 }),
    );
    expect(container.querySelector("[data-merge]")?.textContent).toBe("A151");
  });

  it("keeps a merge's text in the table once its first column scrolls away", async () => {
    // A wide merge across row 1 whose first cell, A1, is far left of view.
    const { container } = await renderSheets([
      sheet({
        columnCount: 120,
        merges: [{ top: 0, left: 0, bottom: 0, right: 119 }],
      }),
    ]);
    const body = scrollBody(container);
    await act(async () => {
      body.scrollLeft = 96 * 80;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    await act(async () => {
      await Promise.resolve();
    });
    const table = screen.getByRole("table");
    const anchor = within(table).getByText("A1");
    expect(anchor.tagName).toBe("TD");
    expect(anchor.getAttribute("aria-colindex")).toBe("1");
    expect(anchor.closest("tr")?.getAttribute("aria-rowindex")).toBe("1");
    expect(anchor.closest("tr")?.querySelector("td")).toBe(anchor);
    expect(within(table).getAllByText("A1")).toHaveLength(1);
  });

  it("keeps the table in row and column order with merges scrolled away", async () => {
    // Two tall merges starting on row 1, both in view below row 190.
    const { container } = await renderSheets([
      sheet({
        rowCount: 5000,
        merges: [
          { top: 0, left: 0, bottom: 400, right: 0 },
          { top: 0, left: 1, bottom: 400, right: 1 },
        ],
      }),
    ]);
    const body = scrollBody(container);
    await act(async () => {
      body.scrollTop = 24 * 190;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    await act(async () => {
      await Promise.resolve();
    });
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
    const first = container.querySelector("tr");
    expect(
      [...(first?.querySelectorAll("td") ?? [])].map((td) => td.textContent),
    ).toEqual(["A1", "B1"]);
  });

  it("keeps a tall merge's text in the table once its first row scrolls away", async () => {
    const { container } = await renderSheets([
      sheet({
        rowCount: 5000,
        merges: [{ top: 150, left: 0, bottom: 400, right: 1 }],
      }),
    ]);
    const body = scrollBody(container);
    await act(async () => {
      body.scrollTop = 24 * 350;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    await act(async () => {
      await Promise.resolve();
    });
    const anchor = within(screen.getByRole("table")).getByText("A151");
    expect(anchor.closest("tr")?.getAttribute("aria-rowindex")).toBe("151");
  });

  it("drops the oldest blocks once their text passes the budget", async () => {
    // Every cell holds 1,000 characters, so each block holds 5,000,000.
    const long = "x".repeat(1_000);
    const heavy = vi.fn(async (request: Parameters<typeof readBlock>[0]) =>
      (await readBlock(request)).map((row) => row.map(() => long)),
    );
    const { container } = await renderSheets(
      [sheet({ rowCount: 5000, columnCount: 3 })],
      { readBlock: heavy },
    );
    const body = container.querySelector("section");
    if (!body) {
      throw new Error("no scroll body");
    }
    const scrollToBlock = async (block: number) => {
      await act(async () => {
        body.scrollTop = 24 * (block * BLOCK_ROWS + 50);
        fireEvent.scroll(body);
        await Promise.resolve();
      });
      await act(async () => {
        await Promise.resolve();
      });
    };
    for (let block = 1; block <= MAX_CACHED_CHARS / 5_000_000; block += 1) {
      await scrollToBlock(block);
    }
    const firstBlockReads = () =>
      heavy.mock.calls.filter(([request]) => request.rowStart === 0).length;
    expect(firstBlockReads()).toBe(1);
    await scrollToBlock(0);
    expect(firstBlockReads()).toBe(2);
  });

  it("keeps every block the cells in view need, past the budget", async () => {
    // Cells of 2,000 characters make each block 10,000,000; a view across a
    // row and a column boundary needs four, twice the budget.
    const filler = ".".repeat(1_999);
    const heavy = vi.fn(async (request: Parameters<typeof readBlock>[0]) =>
      (await readBlock(request)).map((row) => row.map((text) => text + filler)),
    );
    const { container } = await renderSheets(
      [sheet({ rowCount: 5000, columnCount: 120 })],
      { readBlock: heavy },
    );
    const body = scrollBody(container);
    await act(async () => {
      body.scrollTop = 24 * 95;
      body.scrollLeft = 96 * 48;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    await act(async () => {
      await Promise.resolve();
    });
    const blocks = new Set(
      heavy.mock.calls.map(([r]) => `${r.rowStart}:${r.columnStart}`),
    );
    expect(blocks).toEqual(new Set(["0:0", "0:50", "100:0", "100:50"]));
    // The first block to arrive is still drawn, beside the last.
    expect(screen.getByText(/^AW96\./)).toBeTruthy();
    expect(screen.getByText(/^AY101\./)).toBeTruthy();
  });

  it("keeps to the budget when blocks arrive after later scrolls", async () => {
    const long = "x".repeat(1_000);
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const heavy = vi.fn(async (request: Parameters<typeof readBlock>[0]) => {
      await held;
      return (await readBlock(request)).map((row) => row.map(() => long));
    });
    const { container } = await renderSheets(
      [sheet({ rowCount: 5000, columnCount: 3 })],
      { readBlock: heavy },
    );
    const body = container.querySelector("section");
    if (!body) {
      throw new Error("no scroll body");
    }
    const scrollToBlock = async (block: number) => {
      await act(async () => {
        body.scrollTop = 24 * (block * BLOCK_ROWS + 50);
        fireEvent.scroll(body);
        await Promise.resolve();
      });
    };
    // Every read is still on its way when the next scroll starts its own.
    for (let block = 1; block <= MAX_CACHED_CHARS / 5_000_000; block += 1) {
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
      heavy.mock.calls.filter(([request]) => request.rowStart === 0).length;
    await scrollToBlock(0);
    expect(firstBlockReads()).toBe(2);
  });

  it("bounds the blocks and boxes of merges that reach the sheet's far corner", async () => {
    const rowCount = 100 * BLOCK_ROWS;
    const columnCount = 100 * BLOCK_COLUMNS;
    const merges = Array.from({ length: 10_000 }, (_, i) => ({
      top: Math.floor(i / 100) * BLOCK_ROWS,
      left: (i % 100) * BLOCK_COLUMNS,
      bottom: rowCount - 1,
      right: columnCount - 1,
    }));
    const empty = vi.fn(
      async (_request: Parameters<typeof readBlock>[0]) => [] as string[][],
    );
    const { container } = await renderSheets(
      [sheet({ rowCount, columnCount, merges })],
      { readBlock: empty },
    );
    const body = scrollBody(container);
    await act(async () => {
      body.scrollTop = 24 * (rowCount - 10);
      body.scrollLeft = 96 * (columnCount - 3);
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    const blocks = new Set(
      empty.mock.calls.map(([r]) => `${r.rowStart}:${r.columnStart}`),
    );
    // The rows and the columns move in two passes, each with its own nearest.
    expect(blocks.size).toBeLessThanOrEqual(2 * MAX_MERGE_BLOCKS + 4);
    expect(
      container.querySelectorAll("[data-merge]").length,
    ).toBeLessThanOrEqual(MAX_MERGES_SHOWN);
    expect(
      blocks.has(`${rowCount - BLOCK_ROWS}:${columnCount - BLOCK_COLUMNS}`),
    ).toBe(true);
  });

  it("draws a merged range as one box with its first cell's text", async () => {
    const { container } = await renderSheets([
      sheet({
        merges: [
          { top: 0, left: 0, bottom: 1, right: 2 },
          { top: 900, left: 0, bottom: 901, right: 1 },
        ],
      }),
    ]);
    const merges = container.querySelectorAll("[data-merge]");
    // The far one is out of view.
    expect(merges).toHaveLength(1);
    expect(merges[0].textContent).toBe("A1");
    expect((merges[0] as HTMLElement).style.getPropertyValue("--w")).toBe(
      `${3 * 96}px`,
    );
    expect((merges[0] as HTMLElement).style.getPropertyValue("--h")).toBe(
      `${2 * 24}px`,
    );
  });

  it("uses the widths and heights the file sets", async () => {
    const { container } = await renderSheets([
      sheet({ columnWidths: { 0: 150 }, rowHeights: { 0: 40 } }),
    ]);
    const cell = container.querySelector(
      'td[aria-colindex="1"]',
    ) as HTMLElement;
    expect(cell.style.getPropertyValue("--w")).toBe("150px");
    expect(cell.style.getPropertyValue("--h")).toBe("40px");
  });

  it("renders a viewport's worth of rows for a file of 1 px rows", async () => {
    const book = sampleWorkbook(400);
    book.Sheets.Data["!rows"] = Array.from({ length: 402 }, () => ({ hpx: 1 }));
    const [parsed] = parseWorkbook(workbookBytes(book, "xlsx")).sheets;
    await renderSheets([parsed.meta]);
    const rows = screen.getByRole("table", { name: "Data" });
    // 320 px of view and ten rows of overscan each way.
    expect(within(rows).getAllByRole("row").length).toBeLessThanOrEqual(
      320 / 16 + 2 * 10 + 1,
    );
  });

  it("offers Load all for a cut-short sheet", async () => {
    const { onLoadAll } = await renderSheets([
      sheet({ rowCount: 10_000, totalRows: 25_000, truncated: true }),
    ]);
    expect(
      screen.getByText("Showing the first 10,000 of 25,000 rows"),
    ).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Load all rows" }),
    );
    expect(onLoadAll).toHaveBeenCalledWith(0);
  });

  it("says a sheet may have more rows when its size is unknown", async () => {
    await renderSheets([
      sheet({ rowCount: 10_000, totalRows: null, truncated: true }),
    ]);
    expect(screen.getByText("Showing the first 10,000 rows")).toBeTruthy();
    expect(
      screen.getByText("The sheet may have more rows than were read."),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Load all rows" })).toBeTruthy();
  });

  it.each([
    ["timeout", "Loading all rows took too long."],
    ["failed", "The rest of this sheet couldn't be read."],
  ] as const)("keeps the rows on screen when Load all fails with %s", async (kind, text) => {
    const failure: SpreadsheetFailure =
      kind === "timeout" ? { kind } : { kind, message: "x" };
    await renderSheets(
      [
        sheet({ rowCount: 10_000, totalRows: 25_000, truncated: true }),
        sheet({ name: "Other" }),
      ],
      { onLoadAll: vi.fn(async () => failure) },
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Load all rows" }),
    );
    expect(screen.getByText(text)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Load all rows" })).toBeNull();
    expect(screen.getByText("A1")).toBeTruthy();
    // The failure stays with its sheet.
    await userEvent.click(screen.getByRole("tab", { name: "Other" }));
    await userEvent.click(screen.getByRole("tab", { name: "Data" }));
    expect(screen.getByText(text)).toBeTruthy();
  });

  it("keeps the scroll position through Load all, and focuses the rows", async () => {
    const short = sheet({
      rowCount: 10_000,
      totalRows: 20_000,
      truncated: true,
    });
    const { container, rerender, onLoadAll } = await renderSheets([short]);
    const body = scrollBody(container);
    await act(async () => {
      body.scrollTop = 24 * 5000;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Load all rows" }),
    );
    expect(onLoadAll).toHaveBeenCalledWith(0);
    readBlock.mockClear();
    rerender(
      <SheetView
        sheets={[
          { ...short, rowCount: 20_000, totalRows: 20_000, truncated: false },
        ]}
        readBlock={readBlock}
        onLoadAll={onLoadAll}
      />,
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(scrollBody(container)).toBe(body);
    expect(body.scrollTop).toBe(24 * 5000);
    expect(document.activeElement).toBe(body);
    expect(readBlock).toHaveBeenCalledWith(
      expect.objectContaining({ rowStart: 50 * BLOCK_ROWS }),
    );
  });

  it("asks to load the sheet in view, not the first", async () => {
    const { onLoadAll } = await renderSheets([
      sheet({ rowCount: 10_000, totalRows: 20_000, truncated: true }),
      sheet({
        name: "Second",
        rowCount: 10_000,
        totalRows: 30_000,
        truncated: true,
      }),
    ]);
    await userEvent.click(screen.getByRole("tab", { name: "Second" }));
    expect(
      screen.getByText("Showing the first 10,000 of 30,000 rows"),
    ).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Load all rows" }),
    );
    expect(onLoadAll).toHaveBeenCalledWith(1);
  });

  it("reads columns past the first block, with headers that follow the scroll", async () => {
    const { container } = await renderSheets([
      sheet({ rowCount: 5000, columnCount: 120 }),
    ]);
    const headers = container.querySelectorAll<HTMLElement>(
      '[aria-hidden="true"] > .ui\\:relative',
    );
    const [columnHeader, rowHeader] = headers;
    expect(columnHeader.firstElementChild?.textContent).toBe("A");
    expect(rowHeader.firstElementChild?.textContent).toBe("1");
    const body = scrollBody(container);
    await act(async () => {
      body.scrollLeft = 96 * 60;
      body.scrollTop = 24 * 300;
      fireEvent.scroll(body);
      await Promise.resolve();
    });
    expect(readBlock).toHaveBeenCalledWith(
      expect.objectContaining({
        columnStart: BLOCK_COLUMNS,
        columnEnd: 2 * BLOCK_COLUMNS,
      }),
    );
    expect(columnHeader.style.transform).toBe(`translateX(${-96 * 60}px)`);
    expect(rowHeader.style.transform).toBe(`translateY(${-24 * 300}px)`);
    expect(screen.getByText("BI301")).toBeTruthy();
  });

  it("offers Load all for a sheet whose cells start past the rows read", async () => {
    const { onLoadAll } = await renderSheets([
      sheet({ rowCount: 0, totalRows: null, truncated: true }),
    ]);
    expect(screen.getByText("No cells in the rows read so far")).toBeTruthy();
    expect(screen.queryByText("This sheet is empty")).toBeNull();
    await userEvent.click(
      screen.getByRole("button", { name: "Load all rows" }),
    );
    expect(onLoadAll).toHaveBeenCalledWith(0);
  });

  it("says when rows past the Load all limit can't be read", async () => {
    // What a Load all leaves for a sheet that claims rows past the limit.
    await renderSheets([
      sheet({
        rowCount: 20_000,
        totalRows: null,
        truncated: true,
        loadable: false,
      }),
    ]);
    expect(
      screen.getByText(`Showing the first ${(20_000).toLocaleString()} rows`),
    ).toBeTruthy();
    expect(
      screen.getByText(
        `This sheet may have rows past row ${(500_000).toLocaleString()}, which can't be previewed.`,
      ),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Load all rows" })).toBeNull();
  });

  it("says when a sheet is too long to load in full", async () => {
    await renderSheets([
      sheet({ rowCount: 500_000, totalRows: 900_000, truncated: true }),
    ]);
    expect(screen.getByText(/can't be previewed in full/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Load all rows" })).toBeNull();
  });

  it("says when the rest of a sheet is too large to preview", async () => {
    await renderSheets([
      sheet({
        rowCount: 600,
        totalRows: 900,
        truncated: true,
        loadable: false,
        sizeLimited: true,
      }),
    ]);
    expect(screen.getByText(`Showing the first 600 of 900 rows`)).toBeTruthy();
    expect(
      screen.getByText("The rest of this sheet is too large to preview."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Load all rows" })).toBeNull();
  });

  it("says when columns past the preview's width are left out", async () => {
    await renderSheets([sheet({ sizeLimited: true })]);
    expect(screen.getByText("Showing the first 8 columns")).toBeTruthy();
    expect(
      screen.getByText("The rest of this sheet is too large to preview."),
    ).toBeTruthy();
  });

  it("says how many sheets the workbook has past those shown", async () => {
    const { rerender } = await renderSheets([sheet()], { omittedSheets: 1 });
    expect(screen.getByText("1 more sheet not shown")).toBeTruthy();
    rerender(
      <SheetView
        sheets={[sheet()]}
        readBlock={readBlock}
        onLoadAll={vi.fn()}
        omittedSheets={1_200}
      />,
    );
    expect(
      screen.getByText(`${(1_200).toLocaleString()} more sheets not shown`),
    ).toBeTruthy();
  });

  it("switches sheets by tab, and leaves Ctrl+PageUp/PageDown to the browser", async () => {
    const { onKeyDown } = await renderSheets([
      sheet(),
      sheet({ name: "Second" }),
      sheet({ name: "Chart", kind: "chart", rowCount: 0, columnCount: 0 }),
    ]);
    await userEvent.click(screen.getByRole("tab", { name: "Second" }));
    expect(screen.getByRole("table", { name: "Second" })).toBeTruthy();
    expect(readBlock).toHaveBeenCalledWith(
      expect.objectContaining({ sheet: 1 }),
    );
    await userEvent.click(screen.getByRole("tab", { name: "Chart" }));
    expect(screen.getByText("This sheet is a chart")).toBeTruthy();

    // Browsers switch their own tabs with these keys, so the sheet stays.
    await userEvent.click(screen.getByRole("tab", { name: "Data" }));
    const body = screen.getByRole("region", { name: "Sheet Data" });
    fireEvent.keyDown(body, { key: "PageDown", ctrlKey: true });
    expect(
      screen.getByRole("tab", { name: "Data" }).getAttribute("aria-selected"),
    ).toBe("true");
    expect(onKeyDown).toHaveBeenCalledTimes(1);
  });

  it("opens on the first sheet Excel would show, and marks hidden ones", async () => {
    await renderSheets([
      sheet({ name: "Secret", hidden: true }),
      sheet({ name: "Shown" }),
    ]);
    expect(
      screen.getByRole("tab", { name: "Shown" }).getAttribute("aria-selected"),
    ).toBe("true");
    expect(
      screen.getByRole("tab", { name: "Secret" }).getAttribute("title"),
    ).toBe("Secret (hidden in Excel)");
  });

  it("explains sheets with nothing to show", async () => {
    await renderSheets([
      sheet({ name: "Empty", rowCount: 0, columnCount: 0 }),
      sheet({ name: "Odd", kind: "unreadable", rowCount: 0, columnCount: 0 }),
    ]);
    expect(screen.getByText("This sheet is empty")).toBeTruthy();
    await userEvent.click(screen.getByRole("tab", { name: "Odd" }));
    expect(screen.getByText("This sheet couldn't be read")).toBeTruthy();
  });

  it("scrolls to the top on a page request and declines highlights", async () => {
    const { ref, container } = await renderSheets([sheet()]);
    const body = container.querySelector("section") as HTMLElement;
    body.scrollTop = 500;
    act(() => ref.current?.scrollToPage(3));
    expect(body.scrollTop).toBe(0);
    expect(ref.current?.scrollToHighlight("x")).toBe(false);
  });

  it("leaves cells blank when a block fails", async () => {
    const failing = vi.fn(async () => {
      throw new Error("gone");
    });
    await renderSheets([sheet()], { readBlock: failing });
    expect(failing).toHaveBeenCalled();
    expect(screen.queryByText("A1")).toBeNull();
  });

  it("renders nothing for a workbook with no sheets", async () => {
    const { container } = await renderSheets([]);
    expect(container.innerHTML).toBe("");
  });

  it("has no accessibility violations", async () => {
    const { container } = await renderSheets([
      sheet({ rowCount: 10_000, totalRows: 20_000, truncated: true }),
      sheet({ name: "Other" }),
    ]);
    await expectNoA11yViolations(container);
  });
});

describe("SheetView Load all", () => {
  const cutShort = (name: string) =>
    sheet({ name, rowCount: 10_000, totalRows: 25_000, truncated: true });
  const loaded = (meta: SheetMeta): SheetMeta => ({
    ...meta,
    rowCount: 25_000,
    truncated: false,
    loadable: false,
  });
  const loadButton = () =>
    screen.getByRole("button", { name: "Load all rows" });

  /** A Load all the test settles, for each sheet asked. */
  function heldLoads() {
    const settle = new Map<
      number,
      (failure: SpreadsheetFailure | null) => void
    >();
    const onLoadAll = vi.fn(
      (index: number) =>
        new Promise<SpreadsheetFailure | null>((resolve) => {
          settle.set(index, resolve);
        }),
    );
    const finish = async (
      index: number,
      failure: SpreadsheetFailure | null,
    ) => {
      await act(async () => {
        settle.get(index)?.(failure);
        await Promise.resolve();
      });
    };
    return { onLoadAll, finish };
  }

  it("keeps each sheet's Load all and its failure to itself", async () => {
    const { onLoadAll, finish } = heldLoads();
    await renderSheets([cutShort("Data"), cutShort("Other")], { onLoadAll });
    await userEvent.click(loadButton());
    await userEvent.click(screen.getByRole("tab", { name: "Other" }));
    expect(loadButton().getAttribute("aria-busy")).toBeNull();
    await userEvent.click(loadButton());
    expect(onLoadAll).toHaveBeenCalledWith(1);
    await finish(0, { kind: "timeout" });
    expect(screen.queryByText("Loading all rows took too long.")).toBeNull();
    expect(loadButton()).toBeTruthy();
    await userEvent.click(screen.getByRole("tab", { name: "Data" }));
    expect(screen.getByText("Loading all rows took too long.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Load all rows" })).toBeNull();
  });

  it("keeps a sheet's Load all busy across a sheet switch, and sends it once", async () => {
    const { onLoadAll, finish } = heldLoads();
    await renderSheets([cutShort("Data"), cutShort("Other")], { onLoadAll });
    await userEvent.click(loadButton());
    await userEvent.click(screen.getByRole("tab", { name: "Other" }));
    await userEvent.click(screen.getByRole("tab", { name: "Data" }));
    expect(loadButton().getAttribute("aria-busy")).toBe("true");
    await userEvent.click(loadButton());
    expect(onLoadAll).toHaveBeenCalledTimes(1);
    await finish(0, { kind: "timeout" });
    expect(screen.getByText("Loading all rows took too long.")).toBeTruthy();
  });

  it("keeps Load all for a sheet whose load the viewer's restart cut off", async () => {
    await renderSheets([cutShort("Data")], {
      onLoadAll: vi.fn(async () => ({ kind: "stopped" }) as const),
    });
    await userEvent.click(loadButton());
    expect(
      screen.getByText("The viewer restarted before all rows loaded."),
    ).toBeTruthy();
    expect(loadButton()).toBeTruthy();
  });

  it("says why a sheet lost the rows it had loaded in full", async () => {
    await renderSheets([cutShort("Data")], {
      loadFailures: new Map([[0, "timeout"]]),
    });
    expect(screen.getByText("Loading all rows took too long.")).toBeTruthy();
  });

  it("reads each block once after Load all, however often the grid scrolls", async () => {
    const { onLoadAll, finish } = heldLoads();
    const short = cutShort("Data");
    const { container, rerender } = await renderSheets([short], {
      onLoadAll,
    });
    await userEvent.click(loadButton());
    rerender(
      <SheetView
        sheets={[loaded(short)]}
        readBlock={readBlock}
        onLoadAll={onLoadAll}
      />,
    );
    await finish(0, null);
    readBlock.mockClear();
    const body = scrollBody(container);
    for (const top of [24, 48]) {
      await act(async () => {
        body.scrollTop = top;
        fireEvent.scroll(body);
        await Promise.resolve();
      });
    }
    expect(readBlock).not.toHaveBeenCalled();
  });

  it("leaves focus where it is if it moved away during Load all", async () => {
    const { onLoadAll, finish } = heldLoads();
    const short = cutShort("Data");
    const { rerender } = render(
      <>
        <input aria-label="Notes" />
        <SheetView
          sheets={[short]}
          readBlock={readBlock}
          onLoadAll={onLoadAll}
        />
      </>,
    );
    await userEvent.click(loadButton());
    const field = screen.getByRole("textbox", { name: "Notes" });
    await userEvent.click(field);
    rerender(
      <>
        <input aria-label="Notes" />
        <SheetView
          sheets={[loaded(short)]}
          readBlock={readBlock}
          onLoadAll={onLoadAll}
        />
      </>,
    );
    await finish(0, null);
    await userEvent.keyboard("hello");
    expect(document.activeElement).toBe(field);
    expect((field as HTMLInputElement).value).toBe("hello");
  });

  it("moves focus to the notice when Load all fails", async () => {
    await renderSheets([cutShort("Data")], {
      onLoadAll: vi.fn(async () => ({ kind: "timeout" }) as const),
    });
    await userEvent.click(loadButton());
    expect(document.activeElement).toBe(
      screen.getByText("Loading all rows took too long.").closest("[role]"),
    );
  });

  it("moves focus to the rows of a sheet that had none before Load all", async () => {
    const { onLoadAll, finish } = heldLoads();
    const empty = sheet({ rowCount: 0, totalRows: null, truncated: true });
    const { container, rerender } = await renderSheets([empty], {
      onLoadAll,
    });
    await userEvent.click(loadButton());
    await finish(0, null);
    rerender(
      <SheetView
        sheets={[
          { ...empty, rowCount: 300, truncated: false, loadable: false },
        ]}
        readBlock={readBlock}
        onLoadAll={onLoadAll}
      />,
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(document.activeElement).toBe(scrollBody(container));
  });
});
