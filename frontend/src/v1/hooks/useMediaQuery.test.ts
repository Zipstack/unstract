import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useMediaQuery } from "./useMediaQuery";

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubMatchMedia(initial: boolean) {
  let matches = initial;
  const listeners = new Map<string, Set<() => void>>();
  const listenersFor = (query: string) => {
    let set = listeners.get(query);
    if (!set) {
      set = new Set();
      listeners.set(query, set);
    }
    return set;
  };
  const matchMedia = vi.fn((media: string) => ({
    media,
    get matches() {
      return matches;
    },
    addEventListener: (_: string, listener: () => void) =>
      listenersFor(media).add(listener),
    removeEventListener: (_: string, listener: () => void) =>
      listenersFor(media).delete(listener),
  }));
  vi.stubGlobal("matchMedia", matchMedia);
  return {
    matchMedia,
    set: (value: boolean) => {
      matches = value;
      act(() => {
        for (const set of listeners.values()) {
          for (const listener of set) {
            listener();
          }
        }
      });
    },
    listenerCount: (query: string) => listenersFor(query).size,
  };
}

it("is false when matchMedia is missing", () => {
  vi.stubGlobal("matchMedia", undefined);
  const { result } = renderHook(() => useMediaQuery("(max-width: 10px)"));
  expect(result.current).toBe(false);
});

it("follows the query as it starts and stops matching, and unsubscribes", () => {
  const media = stubMatchMedia(true);
  const { result, unmount } = renderHook(() =>
    useMediaQuery("(max-width: 10px)"),
  );
  expect(result.current).toBe(true);
  media.set(false);
  expect(result.current).toBe(false);
  expect(media.listenerCount("(max-width: 10px)")).toBe(1);
  // One list for the query, however often the snapshot is read.
  expect(media.matchMedia).toHaveBeenCalledTimes(1);
  unmount();
  expect(media.listenerCount("(max-width: 10px)")).toBe(0);
});

it("moves its listener to the new query when the query changes", () => {
  const media = stubMatchMedia(false);
  const { rerender } = renderHook(({ query }) => useMediaQuery(query), {
    initialProps: { query: "(max-width: 10px)" },
  });
  expect(media.listenerCount("(max-width: 10px)")).toBe(1);
  rerender({ query: "(max-width: 20px)" });
  expect(media.listenerCount("(max-width: 10px)")).toBe(0);
  expect(media.listenerCount("(max-width: 20px)")).toBe(1);
});
