/**
 * localStorage the browser already holds before a test's first navigation,
 * from UNSTRACT_E2E_LOCAL_STORAGE: a JSON object of string keys and values.
 *
 * For state a real user's browser would carry into the app and the stack
 * cannot seed, such as a choice made on a page before sign-in. A deployment
 * sets it for its own group; unset, nothing is written.
 *
 *   UNSTRACT_E2E_LOCAL_STORAGE='{"someKey":"someValue"}'
 *
 * A key already in storage is left as it is, so a value the app or the test
 * writes survives the next load.
 */

import type { BrowserContext } from "@playwright/test";
import { LOCAL_STORAGE_SEED_ENV, rawLocalStorageSeed } from "./env.ts";
import { test as base } from "./tags.ts";

export type LocalStorageSeed = Readonly<Record<string, string>>;

/** The seed `raw` describes; empty when unset. Anything else throws. */
export function parseLocalStorageSeed(
  raw: string | undefined,
): LocalStorageSeed {
  if (!raw?.trim()) {
    return {};
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    throw new Error(
      `${LOCAL_STORAGE_SEED_ENV} is not JSON: ${err instanceof Error ? err.message : String(err)}`,
    );
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error(
      `${LOCAL_STORAGE_SEED_ENV} must be a JSON object of string values, got ${raw}`,
    );
  }
  const entries = Object.entries(parsed);
  const notString = entries.find(([, value]) => typeof value !== "string");
  if (notString) {
    throw new Error(
      `${LOCAL_STORAGE_SEED_ENV}: "${notString[0]}" must be a string, got ${JSON.stringify(notString[1])}`,
    );
  }
  return Object.fromEntries(entries) as LocalStorageSeed;
}

/** This run's seed. Parsed once, so a malformed value fails the whole run. */
export const LOCAL_STORAGE_SEED = parseLocalStorageSeed(rawLocalStorageSeed());

function writeMissing(entries: [string, string][]): void {
  for (const [key, value] of entries) {
    if (localStorage.getItem(key) === null) {
      localStorage.setItem(key, value);
    }
  }
}

/** Writes `seed` into every page of `context` on load; nothing when empty. */
export async function seedLocalStorage(
  context: BrowserContext,
  seed: LocalStorageSeed,
): Promise<void> {
  const entries = Object.entries(seed);
  if (entries.length) {
    await context.addInitScript(writeMissing, entries);
  }
}

export const test = base.extend<{ localStorageSeeded: undefined }>({
  /*
   * Auto, so a test that never signs in gets the seed too; `session` also
   * depends on it, so the sign-in's first navigation already sees it.
   */
  localStorageSeeded: [
    async ({ context }, use) => {
      await seedLocalStorage(context, LOCAL_STORAGE_SEED);
      await use(undefined);
    },
    { auto: true },
  ],
});
