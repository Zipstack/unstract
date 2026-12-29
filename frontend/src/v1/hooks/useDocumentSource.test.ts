import { renderHook, waitFor } from "@testing-library/react";
import type { DocumentFile } from "@v1/lib/documents/documentSource";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useDocumentSource } from "./useDocumentSource";

const PDF: DocumentFile = {
  data: new Uint8Array([1]),
  contentType: "application/pdf",
};
const PNG: DocumentFile = {
  data: new Uint8Array([2]),
  contentType: "image/png",
  name: "scan.png",
};

let created = 0;
const revoke = vi.fn();

beforeEach(() => {
  created = 0;
  revoke.mockClear();
  vi.spyOn(URL, "createObjectURL").mockImplementation(() => {
    created += 1;
    return `blob:${created}`;
  });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(revoke);
});

afterEach(() => vi.restoreAllMocks());

describe("useDocumentSource", () => {
  it("is null without a file", () => {
    const { result } = renderHook(() => useDocumentSource(null));
    expect(result.current).toBeNull();
  });

  it("keeps the same source while the file is the same", () => {
    const { result, rerender } = renderHook(({ f }) => useDocumentSource(f), {
      initialProps: { f: PDF },
    });
    const first = result.current;
    expect(first).toEqual({ kind: "data", data: PDF.data });
    rerender({ f: PDF });
    expect(result.current).toBe(first);
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("gives the new PDF when the file changes from one PDF to another", () => {
    const other: DocumentFile = { ...PDF, data: new Uint8Array([9]) };
    const { result, rerender } = renderHook(({ f }) => useDocumentSource(f), {
      initialProps: { f: PDF },
    });
    rerender({ f: other });
    expect(result.current).toEqual({ kind: "data", data: other.data });
  });

  it("never gives a revoked URL when coming back to an image", async () => {
    const renders: unknown[] = [];
    const { result, rerender } = renderHook(
      ({ f }: { f: DocumentFile }) => {
        const source = useDocumentSource(f);
        renders.push(source);
        return source;
      },
      { initialProps: { f: PNG } },
    );
    await waitFor(() =>
      expect(result.current).toMatchObject({ kind: "image", url: "blob:1" }),
    );
    rerender({ f: PDF });
    renders.length = 0;
    rerender({ f: PNG });
    await waitFor(() =>
      expect(result.current).toMatchObject({ kind: "image", url: "blob:2" }),
    );
    expect(renders).not.toContainEqual(
      expect.objectContaining({ url: "blob:1" }),
    );
  });

  it("shows an image from an object URL, revoked when the file changes or on unmount", async () => {
    const { result, rerender, unmount } = renderHook(
      ({ f }: { f: DocumentFile }) => useDocumentSource(f),
      { initialProps: { f: PNG } },
    );
    await waitFor(() =>
      expect(result.current).toEqual({
        kind: "image",
        url: "blob:1",
        alt: "scan.png",
      }),
    );
    const next: DocumentFile = { ...PNG, data: new Uint8Array([3]) };
    rerender({ f: next });
    expect(revoke).toHaveBeenCalledWith("blob:1");
    await waitFor(() =>
      expect(result.current).toMatchObject({ kind: "image", url: "blob:2" }),
    );
    rerender({ f: PDF });
    expect(revoke).toHaveBeenCalledWith("blob:2");
    expect(result.current).toEqual({ kind: "data", data: PDF.data });
    rerender({ f: PNG });
    unmount();
    expect(revoke).toHaveBeenCalledWith("blob:3");
  });
});
