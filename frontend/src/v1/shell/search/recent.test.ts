import { afterEach, expect, it, vi } from "vitest";
import {
  addRecent,
  RECENT_LIMIT,
  type RecentItem,
  readRecent,
  recentKey,
} from "./recent";

const KEY = recentKey("7", "org-1");
const item = (id: string): RecentItem => ({
  type: "workflow",
  id,
  name: `Workflow ${id}`,
  label: "Workflows",
  route: { key: "workflow.detail", params: { id } },
});

afterEach(() => localStorage.clear());

it("is keyed per user and organisation", () => {
  expect(KEY).toBe("unstract.v1.search.recent.7.org-1");
});

it("keeps the newest first, without duplicates, up to the limit", () => {
  for (let i = 0; i < RECENT_LIMIT + 2; i++) {
    addRecent(KEY, item(String(i)));
  }
  addRecent(KEY, item("5"));
  const ids = readRecent(KEY).map((r) => r.id);
  expect(ids).toHaveLength(RECENT_LIMIT);
  expect(ids[0]).toBe("5");
  expect(ids.filter((id) => id === "5")).toHaveLength(1);
});

it("keeps two items of different types that share an id", () => {
  addRecent(KEY, item("1"));
  addRecent(KEY, { ...item("1"), type: "connector", name: "Connector 1" });
  expect(readRecent(KEY).map((r) => `${r.type}:${r.id}`)).toEqual([
    "connector:1",
    "workflow:1",
  ]);
});

it("reads malformed storage as nothing", () => {
  localStorage.setItem(KEY, "{not json");
  expect(readRecent(KEY)).toEqual([]);
  localStorage.setItem(KEY, JSON.stringify({ a: 1 }));
  expect(readRecent(KEY)).toEqual([]);
  localStorage.setItem(
    KEY,
    JSON.stringify([
      { id: "x" },
      { ...item("2"), route: { params: { id: "2" } } },
      { ...item("3"), route: { key: "workflow.detail" } },
      item("1"),
    ]),
  );
  expect(readRecent(KEY).map((r) => r.id)).toEqual(["1"]);
});

it("still returns the list when storage refuses the write", () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("quota");
  });
  expect(addRecent(KEY, item("1")).map((r) => r.id)).toEqual(["1"]);
});
