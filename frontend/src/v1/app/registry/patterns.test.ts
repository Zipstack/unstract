import { readFileSync } from "node:fs";
import path from "node:path";
import { API_HUB_PREFIX, LLM_WHISPERER_PREFIX } from "@v1/lib/organizations";
import { describe, expect, it } from "vitest";
import { RESERVED_FIRST_SEGMENTS } from "./patterns";

// The v1 files tests/e2e/ui-v1/contract/ loads with plain Node.
const HARNESS_FILES = [
  "types.ts",
  "entries.ts",
  "validate.ts",
  "patterns.ts",
  "../../lib/oldVersion.ts",
  "../../lib/rail.ts",
  "../../lib/theme.ts",
  "../../lib/testIds.ts",
  "../../components/patterns/document-viewer/gallery.targets.ts",
];

const MODULE_SPECIFIER =
  /^(?:import\s*|(?:import|export)\b[^"';]*?\bfrom\s*)["']([^"']+)["']/gm;

describe("registry files the E2E harness loads", () => {
  it("reserves LLMWhisperer's prefix, spelled as lib/organizations has it", () => {
    expect(RESERVED_FIRST_SEGMENTS).toContain(LLM_WHISPERER_PREFIX);
  });

  it("reserves API Hub's prefix, spelled as lib/organizations has it", () => {
    expect(RESERVED_FIRST_SEGMENTS).toContain(API_HUB_PREFIX);
  });

  it.each(
    HARNESS_FILES,
  )("%s imports and re-exports only its siblings, by ./", (file) => {
    const source = readFileSync(path.join(import.meta.dirname, file), "utf8");
    const specifiers = [...source.matchAll(MODULE_SPECIFIER)]
      .map((match) => match[1])
      .filter((specifier) => specifier !== undefined);
    expect(specifiers.filter((s) => !s.startsWith("./"))).toEqual([]);
  });
});
