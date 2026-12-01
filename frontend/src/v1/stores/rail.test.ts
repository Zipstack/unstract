import { RAIL_STORAGE_KEY } from "@v1/lib/rail";
import { expect, it } from "vitest";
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
