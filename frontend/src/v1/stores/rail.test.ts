import { RAIL_NARROW_QUERY, RAIL_STORAGE_KEY } from "@v1/lib/rail";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createRailStore } from "./rail";

function fakeStorage(initial: Record<string, string>) {
  const data = { ...initial };
  return {
    getItem: (k: string) => data[k] ?? null,
    setItem: (k: string, v: string) => {
      data[k] = v;
    },
    data,
  };
}

it("starts collapsed on a narrow viewport although expanded is stored", () => {
  const store = createRailStore({
    storage: fakeStorage({ [RAIL_STORAGE_KEY]: "expanded" }),
    narrow: true,
  });
  expect(store.getState().state).toBe("collapsed");
  expect(store.getState().stored).toBe("expanded");
});

it("stays expanded on a narrow viewport once the user expands it", () => {
  const store = createRailStore({ storage: fakeStorage({}), narrow: true });
  store.getState().toggle();
  store.getState().setNarrow(true);
  expect(store.getState().state).toBe("expanded");
  expect(store.getState().touched).toBe(true);
});

it("persists a toggle and survives a new store on the same storage", () => {
  const storage = fakeStorage({});
  createRailStore({ storage }).getState().toggle();
  expect(storage.data[RAIL_STORAGE_KEY]).toBe("collapsed");
  expect(createRailStore({ storage }).getState().state).toBe("collapsed");
});

it("widening the viewport restores the stored state when the user has not toggled", () => {
  const store = createRailStore({ storage: fakeStorage({}), narrow: true });
  expect(store.getState().state).toBe("collapsed");
  store.getState().setNarrow(false);
  expect(store.getState().state).toBe("expanded");
  store.getState().setNarrow(true);
  expect(store.getState().state).toBe("collapsed");
});

it("an unreadable or unknown stored value means expanded", () => {
  const broken = {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("blocked");
    },
  };
  const store = createRailStore({ storage: broken });
  expect(store.getState().state).toBe("expanded");
  expect(() => store.getState().toggle()).not.toThrow();
  expect(store.getState().state).toBe("collapsed");

  const unknown = createRailStore({
    storage: fakeStorage({ [RAIL_STORAGE_KEY]: "wide" }),
  });
  expect(unknown.getState().state).toBe("expanded");
});

it("works without storage", () => {
  const store = createRailStore();
  expect(store.getState().state).toBe("expanded");
  expect(store.getState().narrow).toBe(false);
  store.getState().toggle();
  expect(store.getState().state).toBe("collapsed");
});

describe("useRailStore at module load", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
    window.localStorage.clear();
  });

  async function loadAppStore() {
    vi.resetModules();
    const { useRailStore } = await import("./rail");
    return useRailStore.getState();
  }

  it("starts collapsed when the narrow query matches", async () => {
    window.localStorage.setItem(RAIL_STORAGE_KEY, "expanded");
    const queries: string[] = [];
    vi.stubGlobal("matchMedia", (query: string) => {
      queries.push(query);
      return { matches: query === RAIL_NARROW_QUERY };
    });
    const state = await loadAppStore();
    expect(queries).toEqual([RAIL_NARROW_QUERY]);
    expect(state.narrow).toBe(true);
    expect(state.state).toBe("collapsed");
  });

  it("starts expanded when matchMedia is missing", async () => {
    vi.stubGlobal("matchMedia", undefined);
    const state = await loadAppStore();
    expect(state.narrow).toBe(false);
    expect(state.state).toBe("expanded");
  });

  it("reads the stored state from localStorage", async () => {
    vi.stubGlobal("matchMedia", undefined);
    window.localStorage.setItem(RAIL_STORAGE_KEY, "collapsed");
    const state = await loadAppStore();
    expect(state.state).toBe("collapsed");
  });
});
