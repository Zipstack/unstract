import { delay, HttpResponse, http, mockApi } from "@v1/test";
import { afterEach, describe, expect, it, vi } from "vitest";
import { followRefusalLogout } from "./logout";

// Shaped like Unstract ID's logout: on the app's origin, landing on /landing.
const LOGOUT_PATH = "/id/logout/";
const LOGOUT_QUERY = "client_id=c&post_logout_redirect_uri=%2Flanding";

/** Serves Unstract ID's logout and records each request's query. */
function serveLogout(
  answer: () => Response | Promise<Response> = () =>
    new HttpResponse(null, { status: 302, headers: { Location: "/landing" } }),
) {
  const queries: string[] = [];
  mockApi(
    http.get(LOGOUT_PATH, ({ request }) => {
      queries.push(new URL(request.url).search.slice(1));
      return answer();
    }),
  );
  return queries;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("followRefusalLogout", () => {
  it.each([
    ["a path", `${LOGOUT_PATH}?${LOGOUT_QUERY}`],
    [
      "a URL on this origin",
      `${window.location.origin}${LOGOUT_PATH}?${LOGOUT_QUERY}`,
    ],
  ])("requests a logout given as %s", async (_, logoutUrl) => {
    const logged = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    const queries = serveLogout();

    await followRefusalLogout({ code: "INS", logout_url: logoutUrl });

    // Once, and not on to /landing: that is unmocked, which fails the test.
    expect(queries).toEqual([LOGOUT_QUERY]);
    expect(logged).not.toHaveBeenCalled();
  });

  it("skips a logout on another origin", async () => {
    // Unmocked: requesting it would fail the test.
    await followRefusalLogout({
      code: "INS",
      logout_url: "https://login.example.com/logout",
    });
  });

  it.each([
    ["no body", undefined],
    ["no logout_url", { code: "INS", domain: "" }],
    ["an empty one", { code: "INS", logout_url: "" }],
    ["a non-string one", { code: "INS", logout_url: 7 }],
    ["an unparsable one", { code: "INS", logout_url: "http://[" }],
  ])("requests nothing for %s", async (_, body) => {
    await followRefusalLogout(body);
  });

  it("resolves when the logout fails", async () => {
    const logged = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    serveLogout(() => HttpResponse.error());

    await followRefusalLogout({ logout_url: LOGOUT_PATH });

    expect(logged).toHaveBeenCalledOnce();
  });

  it("logs a logout that Unstract ID refuses, and resolves", async () => {
    const logged = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    serveLogout(() => new HttpResponse("Logout refused", { status: 400 }));

    await followRefusalLogout({ logout_url: LOGOUT_PATH });

    expect(logged).toHaveBeenCalledExactlyOnceWith(
      "Logout after a refused sign-in answered 400",
    );
  });

  it("gives up on a logout that does not answer", async () => {
    const logged = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    const queries = serveLogout(async () => {
      await delay("infinite");
      return new HttpResponse(null, { status: 302 });
    });

    await followRefusalLogout({ logout_url: LOGOUT_PATH }, 20);

    expect(queries).toHaveLength(1);
    expect(logged).toHaveBeenCalledOnce();
  });
});
