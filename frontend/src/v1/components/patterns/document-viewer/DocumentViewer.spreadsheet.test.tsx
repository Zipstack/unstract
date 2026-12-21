import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { SpreadsheetHandle } from "@v1/lib/spreadsheet/client";
import {
  type SheetMeta,
  SpreadsheetError,
  type SpreadsheetFailure,
  type SpreadsheetSource,
} from "@v1/lib/spreadsheet/types";
import { installResizeObserver, stubLayout } from "@v1/test";
import { createRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DocumentViewer, type DocumentViewerHandle } from "./DocumentViewer";
import { ViewerStatus } from "./ViewerStatus";

const { openSpreadsheet } = vi.hoisted(() => ({ openSpreadsheet: vi.fn() }));
vi.mock("@v1/lib/spreadsheet/client", () => ({ openSpreadsheet }));

const META: SheetMeta = {
  name: "Data",
  kind: "grid",
  hidden: false,
  rowCount: 20,
  columnCount: 3,
  totalRows: 20,
  truncated: false,
  loadable: false,
  merges: [],
  columnWidths: {},
  rowHeights: {},
};

function source(): SpreadsheetSource {
  return { kind: "spreadsheet", data: new Uint8Array([1]), format: "xlsx" };
}

function handle(info: Promise<{ sheets: SheetMeta[] }>): SpreadsheetHandle {
  info.catch(() => undefined);
  return {
    info,
    rows: vi.fn(async () => [["cell"]]),
    loadAll: vi.fn(async () => META),
    destroy: vi.fn(),
  };
}

async function settle() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

beforeEach(() => {
  openSpreadsheet.mockReset();
  installResizeObserver();
  stubLayout();
});

describe("DocumentViewer with a spreadsheet", () => {
  it("shows the sheet, with no paging or zoom", async () => {
    openSpreadsheet.mockReturnValue(
      handle(Promise.resolve({ sheets: [META] })),
    );
    render(<DocumentViewer source={source()} switcher={<span>switch</span>} />);
    expect(screen.getByRole("status").textContent).toContain("Loading");
    await settle();
    expect(screen.getByRole("table", { name: "Data" })).toBeTruthy();
    expect(screen.getByText("switch")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /zoom/i })).toBeNull();
  });

  it("drops highlight requests and scrolls to the top for a page request", async () => {
    openSpreadsheet.mockReturnValue(
      handle(Promise.resolve({ sheets: [META] })),
    );
    const ref = createRef<DocumentViewerHandle>();
    render(
      <DocumentViewer ref={ref} source={source()} activeHighlightId="h1" />,
    );
    await settle();
    act(() => {
      ref.current?.scrollToHighlight("h1");
      ref.current?.scrollToPage(0);
    });
    expect(screen.getByRole("table", { name: "Data" })).toBeTruthy();
  });

  it("explains a failure and retries", async () => {
    openSpreadsheet
      .mockReturnValueOnce(
        handle(Promise.reject(new SpreadsheetError({ kind: "timeout" }))),
      )
      .mockReturnValueOnce(handle(Promise.resolve({ sheets: [META] })));
    render(<DocumentViewer source={source()} />);
    await settle();
    expect(screen.getByRole("alert").textContent).toContain("took too long");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    await settle();
    expect(screen.getByRole("table", { name: "Data" })).toBeTruthy();
  });
});

describe("ViewerStatus for a spreadsheet", () => {
  const cases: [SpreadsheetFailure, string, boolean][] = [
    [{ kind: "encrypted" }, "password-protected", false],
    [{ kind: "too-large", limit: "file" }, "Files over 30 MB", false],
    [{ kind: "too-large", limit: "unpacked" }, "more than 100 MB", false],
    [{ kind: "unsupported" }, "isn't a spreadsheet", false],
    [{ kind: "timeout" }, "too long", true],
    [{ kind: "failed", message: "Worker stopped." }, "Worker stopped.", true],
  ];

  it.each(cases)("explains %o", async (failure, text, retry) => {
    const onRetry = vi.fn();
    render(
      <ViewerStatus
        state={{ status: "sheet-failed", failure }}
        onRetry={onRetry}
        onSubmitPassword={vi.fn()}
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain(text);
    const button = screen.queryByRole("button", { name: "Retry" });
    expect(button !== null).toBe(retry);
    if (button) {
      await userEvent.click(button);
      expect(onRetry).toHaveBeenCalled();
    }
  });
});
