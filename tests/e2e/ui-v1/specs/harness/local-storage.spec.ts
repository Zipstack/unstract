/**
 * Self-test for UNSTRACT_E2E_LOCAL_STORAGE (fixtures/storage.ts): what it
 * accepts, that a seed is in storage before the page's own scripts run, that
 * an empty one writes nothing, and that this run's seed reached the page.
 * No stack needed: the page is a stub served on the app's origin.
 */

import type { Page } from "@playwright/test";
import { DIST, expect, test } from "../../fixtures/index.ts";
import {
  LOCAL_STORAGE_SEED,
  parseLocalStorageSeed,
  seedLocalStorage,
} from "../../fixtures/storage.ts";

/** What the page's first script saw in storage, before anything else ran. */
const STUB = `<html><head><script>
  window.__seenAtLoad = Object.fromEntries(Object.entries(localStorage));
</script></head><body></body></html>`;

async function openStub(page: Page): Promise<Record<string, string>> {
  await page.route("**/*", (route) =>
    route.fulfill({ contentType: "text/html", body: STUB }),
  );
  await page.goto("/");
  return page.evaluate(
    () =>
      (window as unknown as { __seenAtLoad: Record<string, string> })
        .__seenAtLoad,
  );
}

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

  test("a seed is in storage before the page's first script", async ({
    page,
    context,
  }) => {
    await seedLocalStorage(context, { "e2e-seed-probe": "seeded" });
    const seen = await openStub(page);
    expect(seen["e2e-seed-probe"]).toBe("seeded");
  });

  test("a value the page already holds is kept", async ({ page, context }) => {
    await seedLocalStorage(context, { "e2e-seed-probe": "seeded" });
    await openStub(page);
    await page.evaluate(() => localStorage.setItem("e2e-seed-probe", "mine"));
    await page.reload();
    expect(
      await page.evaluate(() => localStorage.getItem("e2e-seed-probe")),
    ).toBe("mine");
  });

  test("an empty seed writes nothing", async ({ page, context }) => {
    await seedLocalStorage(context, {});
    const seen = await openStub(page);
    // Only what this run's own seed put there.
    expect(seen).toEqual(LOCAL_STORAGE_SEED);
  });

  test("every test starts with this run's seed, and nothing when unset", async ({
    page,
  }) => {
    expect(await openStub(page)).toEqual(LOCAL_STORAGE_SEED);
  });
});
