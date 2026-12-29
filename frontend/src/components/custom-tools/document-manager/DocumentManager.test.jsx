import { act, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

/** Tests original-file downloads and spreadsheet previews. */
const XLSX =
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

const axiosPrivate = vi.fn();
const store = {
  selectedDoc: { document_id: "doc-1", document_name: "book.xlsx" },
  listOfDocs: [],
  details: { tool_id: "tool-1" },
  indexDocs: [],
  isSimplePromptStudio: false,
  isPublicSource: false,
  refreshRawView: false,
  selectedHighlight: null,
};

vi.mock("../../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => axiosPrivate,
}));
vi.mock("../../../hooks/usePostHogEvents", () => ({
  default: () => ({ setPostHogCustomEvent: vi.fn() }),
}));
vi.mock("../../../store/custom-tool-store", () => ({
  useCustomToolStore: () => store,
}));
vi.mock("../../../store/session-store", () => ({
  useSessionStore: () => ({ sessionDetails: { orgId: "org_test" } }),
}));
vi.mock("react-router-dom", async () => ({
  ...(await vi.importActual("react-router-dom")),
  useParams: () => ({ id: "tool-1" }),
}));
vi.mock("../pdf-viewer/PdfViewer", () => ({
  PdfViewer: () => <div>pdf viewer</div>,
}));
vi.mock("../manage-docs-modal/ManageDocsModal", () => ({
  ManageDocsModal: () => null,
}));
vi.mock("../sheet-preview/SheetPreview", () => ({
  SheetPreview: ({ source }) => (
    <div data-testid="sheet-preview">
      {`${source.format} ${source.name} ${source.data.byteLength}`}
    </div>
  ),
}));

const { DocumentManager } = await import("./DocumentManager");

const BYTES = new ArrayBuffer(5);

/** Replies like the backend: `fetch_contents_ide` for each view type, the original file for /document/. */
function backend({
  originalType,
  original = Promise.resolve({ data: BYTES }),
}) {
  axiosPrivate.mockImplementation(({ url }) => {
    if (url.includes("/document/")) {
      return original;
    }
    if (url.includes("view_type=ORIGINAL") && originalType === null) {
      return Promise.reject({ response: { status: 500 } });
    }
    if (url.includes("view_type=ORIGINAL")) {
      return Promise.resolve({
        data: { data: "Preview not available", mime_type: originalType },
      });
    }
    return Promise.resolve({ data: { data: "extracted text" } });
  });
}

function renderManager() {
  return render(
    <DocumentManager
      generateIndex={vi.fn()}
      handleUpdateTool={vi.fn()}
      handleDocChange={vi.fn()}
    />,
  );
}

function documentRequests() {
  return axiosPrivate.mock.calls
    .map(([options]) => options)
    .filter(({ url }) => url.includes("/document/"));
}

beforeEach(() => {
  axiosPrivate.mockReset();
  store.selectedDoc = { document_id: "doc-1", document_name: "book.xlsx" };
  store.isPublicSource = false;
  store.isSimplePromptStudio = false;
});

describe("DocumentManager with no document selected", () => {
  it("renders an empty project without a spreadsheet", () => {
    store.selectedDoc = null;
    backend({ originalType: XLSX });
    renderManager();

    expect(screen.queryByTestId("sheet-preview")).not.toBeInTheDocument();
    expect(documentRequests()).toEqual([]);
  });
});

describe("DocumentManager with an Excel document", () => {
  it("previews the original file and stays on the document tab", async () => {
    backend({ originalType: XLSX });
    renderManager();

    expect(await screen.findByTestId("sheet-preview")).toHaveTextContent(
      "xlsx book.xlsx 5",
    );
    expect(documentRequests()).toEqual([
      {
        url: "/api/v1/unstract/org_test/prompt-studio/tool-1/document/?document_id=doc-1",
        method: "GET",
        responseType: "arraybuffer",
      },
    ]);
    expect(screen.queryByText("extracted text")).not.toBeInTheDocument();
    expect(screen.getByText("Spreadsheet View")).toBeInTheDocument();
    expect(screen.queryByText("PDF View")).not.toBeInTheDocument();
  });

  it("downloads the file once when the pane fetches the same document again", async () => {
    backend({ originalType: XLSX });
    const view = renderManager();
    const preview = await screen.findByTestId("sheet-preview");

    // The store hands over a new object for the same document, as it does
    // when the project loads; the pane fetches its views again.
    store.selectedDoc = { ...store.selectedDoc };
    view.rerender(
      <DocumentManager
        generateIndex={vi.fn()}
        handleUpdateTool={vi.fn()}
        handleDocChange={vi.fn()}
      />,
    );
    await waitFor(() =>
      expect(
        axiosPrivate.mock.calls.filter(([{ url }]) =>
          url.includes("view_type=ORIGINAL"),
        ),
      ).toHaveLength(2),
    );
    await act(async () => {
      await Promise.resolve();
    });

    expect(documentRequests()).toHaveLength(1);
    // The same preview stays mounted, so the file is not parsed again.
    expect(screen.getByTestId("sheet-preview")).toBe(preview);
  });

  it("downloads again after a failed download", async () => {
    backend({ originalType: XLSX, original: Promise.reject(new Error("x")) });
    const view = renderManager();
    await screen.findByText(/couldn't be downloaded/);

    store.selectedDoc = { ...store.selectedDoc };
    backend({ originalType: XLSX });
    view.rerender(
      <DocumentManager
        generateIndex={vi.fn()}
        handleUpdateTool={vi.fn()}
        handleDocChange={vi.fn()}
      />,
    );

    expect(await screen.findByTestId("sheet-preview")).toBeInTheDocument();
    expect(documentRequests()).toHaveLength(2);
  });

  it.each([
    ["sheet.ods", "ods"],
    ["old.xls", "xls"],
  ])("previews %s by its name when the text preview can't read it", async (name, format) => {
    store.selectedDoc = { document_id: "doc-1", document_name: name };
    backend({ originalType: null });
    renderManager();

    expect(await screen.findByTestId("sheet-preview")).toHaveTextContent(
      `${format} ${name} 5`,
    );
    expect(screen.getByText("Spreadsheet View")).toBeInTheDocument();
  });

  it("downloads nothing when the text preview fails for a file that isn't a spreadsheet", async () => {
    store.selectedDoc = { document_id: "doc-1", document_name: "notes.docx" };
    backend({ originalType: null });
    renderManager();

    await waitFor(() =>
      expect(
        axiosPrivate.mock.calls.some(([{ url }]) =>
          url.includes("view_type=ORIGINAL"),
        ),
      ).toBe(true),
    );
    expect(documentRequests()).toEqual([]);
    expect(screen.queryByTestId("sheet-preview")).not.toBeInTheDocument();
  });

  it("says so when the download fails", async () => {
    backend({
      originalType: XLSX,
      original: Promise.reject(new Error("network")),
    });
    renderManager();

    expect(
      await screen.findByText(
        "The spreadsheet couldn't be downloaded. The Raw View tab shows the extracted text.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("sheet-preview")).not.toBeInTheDocument();
  });

  it("drops a download that lands after the user moved to another document", async () => {
    let finish;
    backend({
      originalType: XLSX,
      original: new Promise((resolve) => {
        finish = resolve;
      }),
    });
    const view = renderManager();
    await waitFor(() => expect(documentRequests()).toHaveLength(1));

    store.selectedDoc = { document_id: "doc-2", document_name: "notes.csv" };
    backend({ originalType: "text/csv" });
    view.rerender(
      <DocumentManager
        generateIndex={vi.fn()}
        handleUpdateTool={vi.fn()}
        handleDocChange={vi.fn()}
      />,
    );
    await act(async () => {
      finish({ data: BYTES });
    });

    expect(await screen.findByText("extracted text")).toBeInTheDocument();
    expect(screen.queryByTestId("sheet-preview")).not.toBeInTheDocument();
  });
});

describe("DocumentManager switching documents", () => {
  it("ignores a late reply for a spreadsheet the user has left", async () => {
    let finish;
    const lateOriginal = new Promise((resolve) => {
      finish = resolve;
    });
    axiosPrivate.mockImplementation(({ url }) => {
      if (url.includes("document_id=doc-1&view_type=ORIGINAL")) {
        return lateOriginal;
      }
      if (url.includes("view_type=ORIGINAL")) {
        return Promise.resolve({
          // "%PDF-" in base64.
          data: { data: "JVBERi0=", mime_type: "application/pdf" },
        });
      }
      return Promise.resolve({ data: { data: "extracted text" } });
    });
    const view = renderManager();

    store.selectedDoc = { document_id: "doc-2", document_name: "scan.pdf" };
    view.rerender(
      <DocumentManager
        generateIndex={vi.fn()}
        handleUpdateTool={vi.fn()}
        handleDocChange={vi.fn()}
      />,
    );
    expect(await screen.findByText("pdf viewer")).toBeInTheDocument();
    await act(async () => {
      finish({ data: { data: "Preview not available", mime_type: XLSX } });
    });

    expect(screen.getByText("pdf viewer")).toBeInTheDocument();
    expect(documentRequests()).toHaveLength(0);
    expect(screen.getByText("PDF View")).toBeInTheDocument();
  });
});

describe("DocumentManager with other non-PDF documents", () => {
  it("keeps the jump to Raw View for a CSV", async () => {
    store.selectedDoc = { document_id: "doc-1", document_name: "rows.csv" };
    backend({ originalType: "text/csv" });
    renderManager();

    expect(await screen.findByText("extracted text")).toBeInTheDocument();
    expect(documentRequests()).toHaveLength(0);
    expect(screen.getByText("PDF View")).toBeInTheDocument();
    expect(screen.queryByText("Spreadsheet View")).not.toBeInTheDocument();
  });
});
