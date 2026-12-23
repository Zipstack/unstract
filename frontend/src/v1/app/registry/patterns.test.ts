import { readFileSync } from "node:fs";
import path from "node:path";
import { LLM_WHISPERER_PREFIX } from "@v1/lib/organizations";
import { describe, expect, it } from "vitest";
import { RESERVED_FIRST_SEGMENTS } from "./patterns";

// The files tests/e2e/ui-v1/contract/registry.ts loads with plain Node.
const HARNESS_FILES = ["types.ts", "entries.ts", "validate.ts", "patterns.ts"];

describe("registry files the E2E harness loads", () => {
  it("reserves LLMWhisperer's prefix, spelled as lib/organizations has it", () => {
    expect(RESERVED_FIRST_SEGMENTS).toContain(LLM_WHISPERER_PREFIX);
  });

  it.each(HARNESS_FILES)("%s imports only its siblings, by ./", (file) => {
    const source = readFileSync(path.join(import.meta.dirname, file), "utf8");
    const specifiers = [...source.matchAll(/^import[^"']*["']([^"']+)["']/gm)]
      .map((match) => match[1])
      .filter((specifier) => specifier !== undefined);
    expect(specifiers.filter((s) => !s.startsWith("./"))).toEqual([]);
  });
});
