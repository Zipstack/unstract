import {
  RAIL_NARROW_BELOW,
  type RailState,
  readRailState,
  writeRailState,
} from "@v1/lib/rail";
import { create, type UseBoundStore } from "zustand";
import { createStore, type StateCreator, type StoreApi } from "zustand/vanilla";

export type RailStore = {
  stored: RailState;
  narrow: boolean;
  /** True once the user has toggled in this page load. */
  touched: boolean;
  /** What the rail shows: on a narrow viewport collapsed until the user toggles, else `stored`. */
  state: RailState;
  /** Flips `state`, persists it and sets `touched`; a refused write is ignored. */
  toggle: () => void;
  setNarrow: (narrow: boolean) => void;
};

export type RailStoreOptions = {
  storage?: Pick<Storage, "getItem" | "setItem"> | null;
  narrow?: boolean;
};

function shownState(
  stored: RailState,
  narrow: boolean,
  touched: boolean,
): RailState {
  return narrow && !touched ? "collapsed" : stored;
}

/** Rail state only; the shell binds the viewport width through setNarrow. */
function railState({
  storage = null,
  narrow = false,
}: RailStoreOptions): StateCreator<RailStore> {
  const stored = readRailState(storage);
  return (set, get) => ({
    stored,
    narrow,
    touched: false,
    state: shownState(stored, narrow, false),
    toggle: () => {
      const next: RailState =
        get().state === "expanded" ? "collapsed" : "expanded";
      writeRailState(storage, next);
      set({ stored: next, touched: true, state: next });
    },
    setNarrow: (value) => {
      set((current) => ({
        narrow: value,
        state: shownState(current.stored, value, current.touched),
      }));
    },
  });
}

/** A standalone store, for tests and isolated trees. */
export function createRailStore(
  options: RailStoreOptions = {},
): StoreApi<RailStore> {
  return createStore<RailStore>()(railState(options));
}

/** Reading localStorage can throw in sandboxed documents; treat that as no storage. */
function browserStorage(): Storage | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

/** Whether the viewport is narrow at load, so the rail does not flash open. */
function initiallyNarrow(): boolean {
  if (
    typeof window === "undefined" ||
    typeof window.matchMedia !== "function"
  ) {
    return false;
  }
  return window.matchMedia(`(max-width: ${RAIL_NARROW_BELOW - 0.02}px)`)
    .matches;
}

/** The app's rail store; the shell keeps `narrow` current with useMediaQuery. */
export const useRailStore: UseBoundStore<StoreApi<RailStore>> =
  create<RailStore>()(
    railState({ storage: browserStorage(), narrow: initiallyNarrow() }),
  );
