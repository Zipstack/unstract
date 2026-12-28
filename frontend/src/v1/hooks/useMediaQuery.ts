import { useCallback, useMemo, useSyncExternalStore } from "react";

function queryList(query: string): MediaQueryList | null {
  if (
    typeof window === "undefined" ||
    typeof window.matchMedia !== "function"
  ) {
    return null;
  }
  return window.matchMedia(query);
}

/** Whether the media query matches, kept current; false when matchMedia is missing. */
export function useMediaQuery(query: string): boolean {
  // One list per query, shared by subscribe and every snapshot read.
  const list = useMemo(() => queryList(query), [query]);
  const subscribe = useCallback(
    (onChange: () => void) => {
      list?.addEventListener("change", onChange);
      return () => list?.removeEventListener("change", onChange);
    },
    [list],
  );
  const getSnapshot = () => list?.matches ?? false;
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}
