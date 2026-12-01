import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useMediaQuery } from "./useMediaQuery";

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubMatchMedia(initial: boolean) {
  let matches = initial;
  const listeners = new Set<() => void>();
  vi.stubGlobal("matchMedia", (media: string) => ({
    media,
    get matches() {
      return matches;
    },
    addEventListener: (_: string, listener: () => void) =>
      listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) =>
      listeners.delete(listener),
  }));
  return {
    set: (value: boolean) => {
      matches = value;
      act(() => {
        for (const listener of listeners) {
          listener();
        }
      });
    },
    listenerCount: () => listeners.size,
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
  expect(media.listenerCount()).toBe(1);
  unmount();
  expect(media.listenerCount()).toBe(0);
});
