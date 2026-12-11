import { DEFAULT_SESSION, HttpResponse, http, mockApi } from "@v1/test";
import { afterEach, expect, it } from "vitest";
import { setOrganizationId } from "./context";
import { ApiError } from "./errors";
import { globalSearchKeys, searchUnstract } from "./globalSearch";

afterEach(() => setOrganizationId(null));

const ORG = DEFAULT_SESSION.organization.id;

it("searches the organisation's endpoint with the query and limit", async () => {
  setOrganizationId(ORG);
  const seen: URL[] = [];
  const body = { query: "inv", groups: [], failed_types: [] };
  mockApi(
    http.get(`*/api/v1/unstract/${ORG}/search/`, ({ request }) => {
      seen.push(new URL(request.url));
      return HttpResponse.json(body);
    }),
  );
  await expect(searchUnstract({ q: "inv", limit: 5 })).resolves.toEqual(body);
  expect(Object.fromEntries(seen[0]?.searchParams ?? [])).toEqual({
    q: "inv",
    limit: "5",
  });
});

it("rejects with an ApiError carrying the status", async () => {
  setOrganizationId(ORG);
  mockApi(
    http.get(`*/api/v1/unstract/${ORG}/search/`, () =>
      HttpResponse.json(
        {
          type: "server_error",
          errors: [{ code: "search_unavailable", detail: "Try again." }],
        },
        { status: 503 },
      ),
    ),
  );
  const error = await searchUnstract({ q: "inv" }).catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect((error as ApiError).status).toBe(503);
});

it("keys results by organisation and source", () => {
  setOrganizationId(ORG);
  expect(globalSearchKeys.results("unstract", { q: "inv" })).toEqual([
    ORG,
    "global-search",
    "list",
    "unstract",
    { q: "inv" },
  ]);
});
