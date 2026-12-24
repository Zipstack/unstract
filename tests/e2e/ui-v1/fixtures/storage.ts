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
 * The browser context starts with it on the app's origin, so it is there
 * before any page loads, and a key the app or a test changes or removes stays
 * that way.
 */

import type { PlaywrightTestOptions } from "@playwright/test";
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

type StorageState = Exclude<
  PlaywrightTestOptions["storageState"],
  string | undefined
>;

/**
 * The browser storage that holds `seed` in `origin`'s localStorage, or
 * undefined when there is nothing to seed.
 */
export function seededStorageState(
  seed: LocalStorageSeed,
  origin: string = new URL(FRONTEND_URL).origin,
): StorageState | undefined {
  const localStorage = Object.entries(seed).map(([name, value]) => ({
    name,
    value,
  }));
  if (!localStorage.length) {
    return undefined;
  }
  return { cookies: [], origins: [{ origin, localStorage }] };
}

/** Storage states built from a seed, so an override can be told apart. */
const seededStates = new WeakSet<object>();

/**
 * Throws when `seed` is set but the context's `storageState` is not the one
 * built from it: a spec's `test.use({ storageState })` replaces the fixture
 * that applies the seed instead of feeding it.
 */
export function assertSeedApplied(
  seed: LocalStorageSeed,
  storageState: PlaywrightTestOptions["storageState"],
): void {
  if (!Object.keys(seed).length) {
    return;
  }
  if (typeof storageState === "object" && seededStates.has(storageState)) {
    return;
  }
  throw new Error(
    `${LOCAL_STORAGE_SEED_ENV} and a spec's own storageState cannot be combined`,
  );
}

interface StorageFixtures {
  /** The seed: this run's UNSTRACT_E2E_LOCAL_STORAGE unless a spec overrides it. */
  localStorageSeed: LocalStorageSeed;
  /** Fails the test when a spec's storageState displaced the seed. */
  localStorageSeedApplied: undefined;
}

/*
 * Through Playwright's `storageState`, so the context starts with the seed:
 * written once, before any page loads, and never again.
 */
export const test = base.extend<StorageFixtures>({
  localStorageSeed: [LOCAL_STORAGE_SEED, { option: true }],
  storageState: async ({ storageState, localStorageSeed }, use) => {
    const seeded = seededStorageState(localStorageSeed);
    if (!seeded) {
      await use(storageState);
      return;
    }
    if (storageState) {
      throw new Error(
        `${LOCAL_STORAGE_SEED_ENV} and the config's storageState cannot be combined`,
      );
    }
    seededStates.add(seeded);
    await use(seeded);
  },
  localStorageSeedApplied: [
    async ({ storageState, localStorageSeed }, use) => {
      assertSeedApplied(localStorageSeed, storageState);
      await use(undefined);
    },
    { auto: true },
  ],
});
