import { queryOptions } from "@tanstack/react-query";
import type { DocumentFile } from "@v1/lib/documents/documentSource";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/* A Prompt Studio project's uploaded documents, as their original files. */

export type DocumentFileParams = Readonly<{
  /** The Prompt Studio project (custom tool) id. */
  toolId: string;
  documentId: string;
}>;

/** The name in `Content-Disposition`: `filename*` (RFC 5987) first, else `filename`. */
export function fileNameOf(
  disposition: string | undefined,
): string | undefined {
  if (!disposition) {
    return undefined;
  }
  const encoded = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(disposition);
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1].trim());
    } catch {
      // A malformed encoding: try the plain name.
    }
  }
  const plain = /filename\s*=\s*"([^"]*)"|filename\s*=\s*([^;]+)/i.exec(
    disposition,
  );
  const name = plain?.[1] ?? plain?.[2]?.trim();
  return name || undefined;
}

/**
 * `GET /api/v1/unstract/<org>/prompt-studio/<toolId>/document/?document_id=`:
 * the document as uploaded, never a converted PDF or an extract. The type is
 * the one the backend detected from the content. Fails with an `ApiError`:
 * `not_found` for a missing document or file, `client` (415) for a type the
 * project doesn't accept.
 */
export async function fetchDocumentFile(
  { toolId, documentId }: DocumentFileParams,
  { signal, org }: RequestOptions = {},
): Promise<DocumentFile> {
  const response = await http.get<ArrayBuffer>(
    orgPath(`/prompt-studio/${encodeURIComponent(toolId)}/document/`, org),
    {
      params: { document_id: documentId },
      responseType: "arraybuffer",
      signal,
    },
  );
  const header = (name: string): string | undefined => {
    const value: unknown = response.headers[name];
    return typeof value === "string" ? value : undefined;
  };
  return {
    data: new Uint8Array(response.data),
    contentType: header("content-type") ?? "application/octet-stream",
    name: fileNameOf(header("content-disposition")),
  };
}

/** Query keys: `[org, "prompt-studio-documents", "file", params]`. */
export const promptStudioDocumentKeys = {
  all: () => [currentOrganizationId(), "prompt-studio-documents"] as const,
  file: (params: DocumentFileParams) =>
    [...promptStudioDocumentKeys.all(), "file", params] as const,
};

export const promptStudioDocumentQueries = {
  /**
   * A document's file. Its bytes don't change under the same id, so it is
   * never refetched while cached, and leaves the cache soon after the viewer
   * stops showing it: a file can be tens of megabytes.
   */
  file: (params: DocumentFileParams) =>
    queryOptions({
      queryKey: promptStudioDocumentKeys.file(params),
      queryFn: ({ queryKey: [org], signal }) =>
        fetchDocumentFile(params, { signal, org }),
      staleTime: Number.POSITIVE_INFINITY,
      gcTime: 30_000,
    }),
};
