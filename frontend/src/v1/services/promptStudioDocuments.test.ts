import { QueryClient } from "@tanstack/react-query";
import { HttpResponse, http as mock, mockApi } from "@v1/test";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setOrganizationId } from "./context";
import { http } from "./http";
import {
  fetchDocumentFile,
  fileNameOf,
  promptStudioDocumentKeys,
  promptStudioDocumentQueries,
} from "./promptStudioDocuments";

const PATH = "/api/v1/unstract/org-1/prompt-studio/tool-1/document/";
const BYTES = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0xff]);
const XLSX =
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

function mockFile(seen: URL[] = []) {
  mockApi(
    mock.get(PATH, ({ request }) => {
      seen.push(new URL(request.url));
      return new HttpResponse(BYTES, {
        headers: {
          "Content-Type": XLSX,
          "Content-Disposition":
            "inline; filename*=UTF-8''Q3%20r%C3%A9sum%C3%A9.xlsx",
        },
      });
    }),
  );
}

afterEach(() => setOrganizationId(null));

describe("fetchDocumentFile", () => {
  it("returns the bytes, the detected type and the uploaded name", async () => {
    setOrganizationId("org-1");
    const seen: URL[] = [];
    mockFile(seen);
    const file = await fetchDocumentFile({
      toolId: "tool-1",
      documentId: "d 1",
    });
    expect(seen[0]?.pathname).toBe(PATH);
    expect(seen[0]?.searchParams.get("document_id")).toBe("d 1");
    expect(Array.from(file.data)).toEqual(Array.from(BYTES));
    expect(file.contentType).toBe(XLSX);
    expect(file.name).toBe("Q3 résumé.xlsx");
  });

  it("fails with the backend's message, read from the binary body", async () => {
    setOrganizationId("org-1");
    mockApi(
      mock.get(PATH, () =>
        HttpResponse.json(
          {
            type: "client_error",
            errors: [{ code: "error", detail: "Unsupported file type." }],
          },
          { status: 415 },
        ),
      ),
    );
    const error = await fetchDocumentFile({
      toolId: "tool-1",
      documentId: "d1",
    }).catch((e: unknown) => e);
    expect(error).toMatchObject({
      kind: "client",
      status: 415,
      message: "Unsupported file type.",
    });
  });

  it("falls back to a generic type when the response names none", async () => {
    setOrganizationId("org-1");
    mockApi(mock.get(PATH, () => new HttpResponse(BYTES)));
    const file = await fetchDocumentFile({
      toolId: "tool-1",
      documentId: "d1",
    });
    expect(file.contentType).toBe("application/octet-stream");
    expect(file.name).toBeUndefined();
  });
});

describe("fileNameOf", () => {
  it.each([
    [undefined, undefined],
    ["inline", undefined],
    ["inline; filename*=UTF-8''a%20b.xlsx", "a b.xlsx"],
    ["attachment; filename*=utf-8''x.pdf; filename=\"y.pdf\"", "x.pdf"],
    ['inline; filename="plain name.csv"', "plain name.csv"],
    ["inline; filename=bare.txt", "bare.txt"],
    ["inline; filename*=UTF-8''%E0%A4%A; filename=\"safe.xls\"", "safe.xls"],
    ['inline; filename=""', undefined],
  ])("reads %s as %s", (disposition, name) => {
    expect(fileNameOf(disposition)).toBe(name);
  });
});

describe("promptStudioDocumentQueries", () => {
  it("keys the file by organisation and fetches for the org in its key", async () => {
    setOrganizationId("org-1");
    mockFile();
    const params = { toolId: "tool-1", documentId: "d1" };
    expect(promptStudioDocumentKeys.file(params)).toEqual([
      "org-1",
      "prompt-studio-documents",
      "file",
      params,
    ]);
    const options = promptStudioDocumentQueries.file(params);
    // The organisation changes after the key is made; the fetch keeps the key's.
    setOrganizationId("org-2");
    const file = await new QueryClient().fetchQuery(options);
    expect(file.name).toBe("Q3 résumé.xlsx");
    expect(promptStudioDocumentQueries.file(params).staleTime).toBe(
      Number.POSITIVE_INFINITY,
    );
  });

  it("passes the query's abort signal to the request", async () => {
    setOrganizationId("org-1");
    mockFile();
    const get = vi.spyOn(http, "get");
    const controller = new AbortController();
    const options = promptStudioDocumentQueries.file({
      toolId: "tool-1",
      documentId: "d1",
    });
    await new QueryClient().fetchQuery({
      ...options,
      queryFn: (context) =>
        // biome-ignore lint/style/noNonNullAssertion: queryOptions always sets queryFn
        options.queryFn!({ ...context, signal: controller.signal }),
    });
    expect(get.mock.calls[0]?.[1]?.signal).toBe(controller.signal);
    get.mockRestore();
  });
});
