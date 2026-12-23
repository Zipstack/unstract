/**
 * Self-test for UNSTRACT_E2E_ORG_SETUP (fixtures/org-setup.ts): what it
 * accepts, which answers count as done, that a path runs once, that a failure
 * names the variable, and that this run's setup is what the variable says. No
 * stack needed: the POSTs go to a local server.
 */

import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { DIST, expect, test } from "../../fixtures/index.ts";
import {
  ORG_SETUP,
  parseOrgSetup,
  runOrgSetup,
} from "../../fixtures/org-setup.ts";

/** The server's answer to a POST, by the path's last segment. */
const ANSWERS: Record<string, [number, string]> = {
  created: [201, '{"message":"created"}'],
  "exists-400": [400, '{"detail":"Subscription already exists"}'],
  "exists-409": [409, ""],
  "bad-400": [400, '{"detail":"Organization id is not valid"}'],
  forbidden: [403, "forbidden"],
};

let server: Server;
let origin: string;
/** POSTs per full path, and the CSRF header each carried. */
const seen = new Map<string, number>();
const tokens = new Map<string, string | undefined>();

/** An org prefix of the test's own, so the worker's memo never crosses tests. */
const prefixFor = (title: string) =>
  `${origin}/${title.replace(/[^a-z0-9]+/gi, "-")}`;

const pathOf = (url: string) => new URL(url).pathname;

test.beforeAll(async () => {
  server = createServer((req, res) => {
    const path = new URL(req.url ?? "/", "http://x").pathname;
    seen.set(path, (seen.get(path) ?? 0) + 1);
    const token = req.headers["x-csrftoken"];
    tokens.set(path, Array.isArray(token) ? token[0] : token);
    const last = path.split("/").filter(Boolean).pop() ?? "";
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
      '["https://elsewhere/x/"]',
      '["../escape/"]',
    ]) {
      expect(() => parseOrgSetup(raw)).toThrow(/UNSTRACT_E2E_ORG_SETUP/);
    }
  });

  test("this run's setup is what the variable says, and nothing when unset", () => {
    expect(ORG_SETUP).toEqual(
      parseOrgSetup(process.env.UNSTRACT_E2E_ORG_SETUP),
    );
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
    ] as const) {
      await expect(
        runOrgSetup(request, prefix, [path], HEADERS),
      ).rejects.toThrow(
        `UNSTRACT_E2E_ORG_SETUP: POST ${prefix}/${path} failed: ${status}`,
      );
    }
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
