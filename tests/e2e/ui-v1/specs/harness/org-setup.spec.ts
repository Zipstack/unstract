/**
 * Self-test for UNSTRACT_E2E_ORG_SETUP (fixtures/org-setup.ts): what it
 * accepts, which answers count as done, that a path runs once, that a failure
 * names the variable, and that the session's step posts under the org's API
 * root with the context's CSRF token. No stack needed: the POSTs go to a
 * local server.
 */

import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { DIST, expect, test } from "../../fixtures/index.ts";
import {
  ORG_SETUP,
  parseOrgSetup,
  runOrgSetup,
  setUpOrg,
} from "../../fixtures/org-setup.ts";

/** The server's answer to a POST, by the path's last segment. */
const ANSWERS: Record<string, [number, string]> = {
  created: [201, '{"message":"created"}'],
  "exists-400": [400, '{"detail":"Step already exists"}'],
  "exists-409": [409, ""],
  "bad-400": [400, '{"detail":"Organization id is not valid"}'],
  forbidden: [403, "forbidden"],
};

let server: Server;
let origin: string;
/** POSTs per full path, and the CSRF header each carried. */
const seen = new Map<string, number>();
const tokens = new Map<string, string | undefined>();

/** A prefix of the test's own, so the worker's memo never crosses tests. */
const prefixFor = (title: string) =>
  `${origin}/${title.replace(/[^a-z0-9]+/gi, "-")}`;

const pathOf = (url: string) => new URL(url).pathname;

async function freePort(): Promise<number> {
  const probe = createServer();
  await new Promise<void>((resolve) => probe.listen(0, "127.0.0.1", resolve));
  const { port } = probe.address() as AddressInfo;
  await new Promise((resolve) => probe.close(resolve));
  return port;
}

test.beforeAll(async () => {
  server = createServer((req, res) => {
    const path = new URL(req.url ?? "/", "http://x").pathname;
    seen.set(path, (seen.get(path) ?? 0) + 1);
    const token = req.headers["x-csrftoken"];
    tokens.set(path, Array.isArray(token) ? token[0] : token);
    const last = path.split("/").filter(Boolean).pop() ?? "";
    // A slashless path redirects to its slash form, which answers a GET:
    // what a list endpoint behind Django's APPEND_SLASH does.
    if (last === "moved") {
      res.writeHead(path.endsWith("/") ? 200 : 301, { location: `${path}/` });
      res.end();
      return;
    }
    const [status, body] =
      req.method === "POST" ? (ANSWERS[last] ?? [404, ""]) : [405, ""];
    res.writeHead(status, { "content-type": "application/json" });
    res.end(body);
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

test.afterAll(async () => {
  await new Promise((resolve) => server.close(resolve));
});

const HEADERS = { "X-CSRFToken": "token" };

test.describe("harness: org setup", { tag: DIST.all }, () => {
  test("unset or blank is no setup", () => {
    expect(parseOrgSetup(undefined)).toEqual([]);
    expect(parseOrgSetup("  ")).toEqual([]);
  });

  test("a JSON list of relative paths is the setup", () => {
    expect(parseOrgSetup('["a/b/", "/c/"]')).toEqual(["a/b/", "/c/"]);
  });

  test("anything else is refused, naming the variable", () => {
    for (const raw of [
      "[a]",
      '{"a":"b"}',
      '"a/"',
      "[1]",
      '[""]',
      '["/"]',
      '["https://elsewhere/x/"]',
      '["x/?a=1"]',
      '[" https://["]',
      '["../escape/"]',
      '["%2e%2e/%2e%2e/x/"]',
      '[".%2E/x"]',
      JSON.stringify(["..\\..\\x/"]),
      JSON.stringify(["..\n/..\n/x"]),
    ]) {
      expect(() => parseOrgSetup(raw), raw).toThrow(/UNSTRACT_E2E_ORG_SETUP/);
    }
  });

  test("the session runs this run's setup unless a spec overrides it", ({
    orgSetup,
  }) => {
    expect(orgSetup).toBe(ORG_SETUP);
  });

  test("the session's step posts under the org's API root with its CSRF token", async ({
    context,
  }, info) => {
    const backend = prefixFor(info.title);
    await context.addCookies([
      { name: "csrftoken", value: "from-cookie", url: origin },
    ]);
    await setUpOrg(context, "org_42", ["created/"], backend);
    const url = pathOf(`${backend}/api/v1/unstract/org_42/created/`);
    expect(seen.get(url)).toBe(1);
    expect(tokens.get(url)).toBe("from-cookie");
  });

  test("no setup sends nothing", async ({ context }, info) => {
    const backend = pathOf(prefixFor(info.title));
    await setUpOrg(context, "org_42", [], prefixFor(info.title));
    expect([...seen.keys()].filter((k) => k.startsWith(backend))).toEqual([]);
  });

  test("a 2xx, a 409 and a 400 saying it already exists are done", async ({
    request,
  }, info) => {
    const prefix = prefixFor(info.title);
    await runOrgSetup(
      request,
      prefix,
      ["created/", "/exists-400/", "exists-409/"],
      HEADERS,
    );
    for (const path of ["created/", "exists-400/", "exists-409/"]) {
      const url = pathOf(`${prefix}/${path}`);
      expect(seen.get(url)).toBe(1);
      expect(tokens.get(url)).toBe("token");
    }
  });

  test("a path already done is not sent again", async ({ request }, info) => {
    const prefix = prefixFor(info.title);
    await runOrgSetup(request, prefix, ["created/"], HEADERS);
    await runOrgSetup(request, prefix, ["created/"], HEADERS);
    expect(seen.get(pathOf(`${prefix}/created/`))).toBe(1);
  });

  test("any other answer fails, naming the variable, the URL and the status", async ({
    request,
  }, info) => {
    const prefix = prefixFor(info.title);
    for (const [path, status] of [
      ["bad-400/", 400],
      ["forbidden/", 403],
      ["missing/", 404],
      ["moved", 301],
    ] as const) {
      await expect(
        runOrgSetup(request, prefix, [path], HEADERS),
      ).rejects.toThrow(
        `UNSTRACT_E2E_ORG_SETUP: POST ${prefix}/${path} failed: ${status}`,
      );
    }
  });

  test("a backend that cannot be reached fails, naming the variable", async ({
    request,
  }) => {
    const prefix = `http://127.0.0.1:${await freePort()}/org`;
    await expect(runOrgSetup(request, prefix, ["x/"], HEADERS)).rejects.toThrow(
      `UNSTRACT_E2E_ORG_SETUP: POST ${prefix}/x/ failed:`,
    );
  });

  test("a failed path is tried again by the next session", async ({
    request,
  }, info) => {
    const prefix = prefixFor(info.title);
    const url = pathOf(`${prefix}/forbidden/`);
    for (const expected of [1, 2]) {
      await expect(
        runOrgSetup(request, prefix, ["forbidden/"], HEADERS),
      ).rejects.toThrow();
      expect(seen.get(url)).toBe(expected);
    }
  });
});
