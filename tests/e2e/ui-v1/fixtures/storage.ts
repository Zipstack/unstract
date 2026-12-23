/**
 * localStorage the browser already holds when a test starts, from
 * UNSTRACT_E2E_LOCAL_STORAGE: a JSON object of string keys and values.
 *
 * For state a real user's browser would carry into the app and the stack
 * cannot seed, such as a choice made on a page before sign-in. A deployment
 * sets it for its own group; unset, nothing is written.
 *
 *   UNSTRACT_E2E_LOCAL_STORAGE='{"someKey":"someValue"}'
 *
 * Written on the app's origin only, at a page's first load there, before the
 * app's scripts run; a key already present is left alone. Once per page: a
 * key the app or a test removes stays removed.
 */

import type { BrowserContext } from "@playwright/test";
import {
  FRONTEND_URL,
  LOCAL_STORAGE_SEED_ENV,
  rawLocalStorageSeed,
} from "./env.ts";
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

/** Marks a tab as seeded, so the seed is written once, not on every load. */
const SEEDED_MARK = "unstract-e2e-local-storage-seeded";

function writeOnce([origin, entries, mark]: [
  string,
  [string, string][],
  string,
]): void {
  try {
    if (location.origin !== origin || sessionStorage.getItem(mark)) {
      return;
    }
    sessionStorage.setItem(mark, "1");
    for (const [key, value] of entries) {
      if (localStorage.getItem(key) === null) {
        localStorage.setItem(key, value);
      }
    }
  } catch {
    // An opaque-origin frame has no storage to seed.
  }
}

/**
 * Writes `seed` into `origin`'s localStorage at the first load of each page
 * of `context`; nothing when empty.
 */
export async function seedLocalStorage(
  context: BrowserContext,
  seed: LocalStorageSeed,
  origin: string = new URL(FRONTEND_URL).origin,
): Promise<void> {
  const entries = Object.entries(seed);
  if (entries.length) {
    const args: [string, [string, string][], string] = [
      origin,
      entries,
      SEEDED_MARK,
    ];
    await context.addInitScript(writeOnce, args);
  }
}

interface StorageFixtures {
  /** The seed: this run's UNSTRACT_E2E_LOCAL_STORAGE unless a spec overrides it. */
  localStorageSeed: LocalStorageSeed;
  /** Applies `localStorageSeed`; never used directly. */
  localStorageSeeded: undefined;
}

export const test = base.extend<StorageFixtures>({
  localStorageSeed: [LOCAL_STORAGE_SEED, { option: true }],
  // Auto, so a test that never signs in is seeded too.
  localStorageSeeded: [
    async ({ context, localStorageSeed }, use) => {
      await seedLocalStorage(context, localStorageSeed);
      await use(undefined);
    },
    { auto: true },
  ],
});
