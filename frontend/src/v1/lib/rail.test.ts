import { expect, it } from "vitest";
import {
  RAIL_NARROW_QUERY,
  RAIL_STORAGE_KEY,
  readRailState,
  writeRailState,
} from "./rail";

it("reads expanded when storage is absent, empty or unknown", () => {
  expect(readRailState(null)).toBe("expanded");
  expect(readRailState({ getItem: () => null })).toBe("expanded");
  expect(readRailState({ getItem: () => "wide" })).toBe("expanded");
});

it("reads a stored collapsed state from its key", () => {
  expect(
    readRailState({
      getItem: (k) => (k === RAIL_STORAGE_KEY ? "collapsed" : null),
    }),
  ).toBe("collapsed");
});

it("ignores absent storage and a refused write", () => {
  expect(() => writeRailState(null, "collapsed")).not.toThrow();
  expect(() =>
    writeRailState(
      {
        setItem: () => {
          throw new Error("quota");
        },
      },
      "collapsed",
    ),
  ).not.toThrow();
});

it("the narrow query matches every width below 1280px", () => {
  expect(RAIL_NARROW_QUERY).toBe("(max-width: 1279.98px)");
});
