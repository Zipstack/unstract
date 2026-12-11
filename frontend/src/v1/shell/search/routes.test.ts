import { describe, expect, it, vi } from "vitest";
import {
  moreUrl,
  patternParams,
  resultUrl,
  type SearchUrlResolver,
  UNSTRACT_LISTS,
  UNSTRACT_ROUTES,
} from "./routes";

/** A registry stub that knows every page and fills the pattern. */
const fill: SearchUrlResolver = (_page, pattern, params) =>
  pattern.replace(/:([A-Za-z0-9_]+)/g, (_, name: string) => params[name]);

describe("resultUrl", () => {
  it.each([
    ["prompt_studio_project.detail", "UN03", "/acme/tools/p1"],
    ["workflow.detail", "UN05", "/acme/workflows/p1"],
    ["api_deployment.detail", "UN06", "/acme/api/p1"],
    ["etl_pipeline.detail", "UN07", "/acme/etl/p1"],
    ["task_pipeline.detail", "UN08", "/acme/task/p1"],
    ["connector.detail", "UN16", "/acme/settings/connectors/p1"],
  ])("maps %s to page %s", (key, page, url) => {
    const resolve = vi.fn(fill);
    expect(
      resultUrl(
        { key, params: { id: "p1" } },
        "acme",
        UNSTRACT_ROUTES,
        resolve,
      ),
    ).toBe(url);
    expect(resolve).toHaveBeenCalledWith(page, expect.any(String), {
      orgName: "acme",
      id: "p1",
    });
  });

  it.each([
    ["LLM", "UN12", "/acme/settings/llms/a1"],
    ["VECTOR_DB", "UN13", "/acme/settings/vectorDbs/a1"],
    ["EMBEDDING", "UN14", "/acme/settings/embedding/a1"],
    ["X2TEXT", "UN15", "/acme/settings/textExtractor/a1"],
  ])("opens a %s adapter on page %s, for detail and info alike", (kind, page, url) => {
    for (const key of ["adapter.detail", "adapter.info"]) {
      const resolve = vi.fn(fill);
      const route = { key, params: { id: "a1", adapter_type: kind } };
      expect(resultUrl(route, "acme", UNSTRACT_ROUTES, resolve)).toBe(url);
      // Only the pattern's params go to the registry, never extras.
      expect(resolve).toHaveBeenCalledWith(page, expect.any(String), {
        orgName: "acme",
        id: "a1",
      });
    }
  });

  it("gives null, without guessing, for an unknown key, adapter kind or a null route", () => {
    const resolve = vi.fn(fill);
    expect(
      resultUrl(
        { key: "review_queue.detail", params: { id: "1" } },
        "acme",
        UNSTRACT_ROUTES,
        resolve,
      ),
    ).toBeNull();
    expect(
      resultUrl(
        { key: "adapter.detail", params: { id: "1", adapter_type: "OCR" } },
        "acme",
        UNSTRACT_ROUTES,
        resolve,
      ),
    ).toBeNull();
    expect(
      resultUrl(
        { key: "toString", params: { id: "1" } },
        "acme",
        UNSTRACT_ROUTES,
        resolve,
      ),
    ).toBeNull();
    expect(resultUrl(null, "acme", UNSTRACT_ROUTES, resolve)).toBeNull();
    expect(resolve).not.toHaveBeenCalled();
  });

  it("never calls the registry with a missing or empty param", () => {
    const resolve = vi.fn(fill);
    expect(
      resultUrl(
        { key: "workflow.detail", params: { id: "" } },
        "acme",
        UNSTRACT_ROUTES,
        resolve,
      ),
    ).toBeNull();
    expect(
      resultUrl(
        { key: "workflow.detail", params: { id: "w1" } },
        "",
        UNSTRACT_ROUTES,
        resolve,
      ),
    ).toBeNull();
    expect(
      resultUrl(
        { key: "workflow.detail", params: {} },
        "acme",
        UNSTRACT_ROUTES,
        resolve,
      ),
    ).toBeNull();
    expect(resolve).not.toHaveBeenCalled();
  });

  it("passes the registry's null through: the page is not declared yet", () => {
    expect(
      resultUrl(
        { key: "workflow.detail", params: { id: "w1" } },
        "acme",
        UNSTRACT_ROUTES,
        () => null,
      ),
    ).toBeNull();
  });
});

describe("moreUrl", () => {
  it("is null until the list search param is agreed (UN-4319)", () => {
    const resolve = vi.fn(fill);
    expect(
      moreUrl("workflow", "inv", "acme", UNSTRACT_LISTS, resolve),
    ).toBeNull();
    expect(resolve).not.toHaveBeenCalled();
  });

  it("resolves the list page, then appends the trimmed, encoded query", () => {
    expect(moreUrl("llm", " a&b ", "acme", UNSTRACT_LISTS, fill, "q")).toBe(
      "/acme/settings/llms?q=a%26b",
    );
    expect(
      moreUrl(
        "workflow",
        "x",
        "acme",
        UNSTRACT_LISTS,
        () => "/v0/workflows?tab=1",
        "q",
      ),
    ).toBe("/v0/workflows?tab=1&q=x");
  });

  it("is null for a type with no list, or a list the registry does not know", () => {
    expect(
      moreUrl("review_queue", "x", "acme", UNSTRACT_LISTS, fill, "q"),
    ).toBeNull();
    expect(
      moreUrl("workflow", "x", "acme", UNSTRACT_LISTS, () => null, "q"),
    ).toBeNull();
  });
});

it("patternParams lists a pattern's params", () => {
  expect(patternParams("/:orgName/settings/llms/:id")).toEqual([
    "orgName",
    "id",
  ]);
  expect(patternParams("/x")).toEqual([]);
});
