/**
 * Self-test for UNSTRACT_E2E_LOCAL_STORAGE (fixtures/storage.ts): what it
 * accepts, that the context starts with the seed on the app's origin, so it
 * is there before the page's own scripts run and is not written again, and
 * that this run's seed reached the page. No stack needed: pages are stubs
 * served by a route.
 */

import type { Page } from "@playwright/test";
import { FRONTEND_URL } from "../../fixtures/env.ts";
import { DIST, expect, test } from "../../fixtures/index.ts";
import {
  assertSeedApplied,
  LOCAL_STORAGE_SEED,
  parseLocalStorageSeed,
} from "../../fixtures/storage.ts";

/** What the page's first script saw in localStorage, before anything else ran. */
const STUB = `<html><head><script>
  window.__seenAtLoad = Object.fromEntries(Object.entries(localStorage));
</script></head><body></body></html>`;

async function openStub(
  page: Page,
  url = "/",
): Promise<Record<string, string>> {
  await page.route("**/*", (route) =>
    route.fulfill({ contentType: "text/html", body: STUB }),
  );
  await page.goto(url);
  return page.evaluate(
    () =>
      (window as unknown as { __seenAtLoad: Record<string, string> })
        .__seenAtLoad,
  );
}

const read = (page: Page, key: string) =>
  page.evaluate((k) => localStorage.getItem(k), key);

/** A key this run's own seed cannot hold, so its value is the override's. */
const PROBE = "unstract-e2e-seed-probe";

test.describe("harness: localStorage seed", { tag: DIST.all }, () => {
  test("unset or blank is no seed", () => {
    expect(parseLocalStorageSeed(undefined)).toEqual({});
    expect(parseLocalStorageSeed("  ")).toEqual({});
  });

  test("a JSON object of strings is the seed", () => {
    expect(parseLocalStorageSeed('{"a":"1","b":"two"}')).toEqual({
      a: "1",
      b: "two",
    });
  });

  test("anything else is refused, naming the variable", () => {
    for (const raw of ["{a:1}", '["a"]', '"a"', "null", '{"a":1}']) {
      expect(() => parseLocalStorageSeed(raw)).toThrow(
        /UNSTRACT_E2E_LOCAL_STORAGE/,
      );
    }
  });

  test("every test starts with this run's seed, and nothing when unset", async ({
    page,
  }) => {
    expect(await openStub(page)).toEqual(LOCAL_STORAGE_SEED);
  });

  test.describe("a seed set for the spec", () => {
    test.use({ localStorageSeed: { [PROBE]: "seeded" } });

    test("is in storage before the page's first script", async ({ page }) => {
      expect((await openStub(page))[PROBE]).toBe("seeded");
    });

    test("keeps a value the page writes over it", async ({ page }) => {
      await openStub(page);
      await page.evaluate((k) => localStorage.setItem(k, "mine"), PROBE);
      await page.reload();
      expect(await read(page, PROBE)).toBe("mine");
    });

    test("does not come back once removed", async ({ page }) => {
      await openStub(page);
      await page.evaluate((k) => localStorage.removeItem(k), PROBE);
      await page.reload();
      expect(await read(page, PROBE)).toBeNull();
    });

    test("is written on the app's origin only", async ({ page }) => {
      const app = new URL(FRONTEND_URL);
      const other = `${app.protocol}//elsewhere.localhost:${app.port || 80}/`;
      expect((await openStub(page, other))[PROBE]).toBeUndefined();
    });
  });

  test("a seed not applied to the context is refused, naming the variable", () => {
    const seed = { [PROBE]: "seeded" };
    for (const state of [
      undefined,
      "state.json",
      { cookies: [], origins: [] },
    ]) {
      expect(() => assertSeedApplied(seed, state)).toThrow(
        /UNSTRACT_E2E_LOCAL_STORAGE/,
      );
    }
    expect(() => assertSeedApplied({}, "state.json")).not.toThrow();
  });

  test.describe("a seed with a spec's own storageState", () => {
    test.use({
      localStorageSeed: { [PROBE]: "seeded" },
      storageState: { cookies: [], origins: [] },
    });

    // The override replaces the fixture that applies the seed; the guard
    // must fail the test rather than let it run without the seed.
    test.fail("fails the test", async ({ page }) => {
      await openStub(page);
    });
  });
});
