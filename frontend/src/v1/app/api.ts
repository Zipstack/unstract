/*
 * The helpers the public entry (`@v1`, src/v1/index.ts) exposes to v0. They
 * live here so v1 code and tests can import them without the entry.
 */

import { LIVE_REGISTRY, V1_DEV_ROUTES } from "@v1/app/registry/live";
import { paramNames } from "@v1/app/registry/patterns";
import {
  type ResolveContext,
  resolvePageHome,
  resolvePageUrl,
} from "@v1/app/registry/resolve";
import type { PageKey } from "@v1/app/registry/types";
import { useOldVersionStore } from "@v1/stores/oldVersion";

/** True in a build with the development-only demo routes (VITE_V1_DEV_ROUTES). */
export const v1DevRoutesEnabled: boolean = V1_DEV_ROUTES;

/**
 * Sets the signed-in user's old-version preference, which only Human Review
 * honours (D14). The version switch then moves the user to the equivalent
 * screen without a reload. True once set; if storage refuses the write, the
 * choice lasts for this session only. False, and no change, while no user is
 * known.
 * For the switch controls on both versions of Human Review (P6-T07).
 */
export function setOldVersion(on: boolean): boolean {
  return useOldVersionStore.getState().setOldVersion(on);
}

function context(): ResolveContext {
  return {
    entries: LIVE_REGISTRY.entries,
    oldVersion: useOldVersionStore.getState().oldVersion,
    homes: LIVE_REGISTRY.homes,
  };
}

/**
 * The URL that opens `page` at one of its v1 route patterns, in the version
 * the user gets: the v1 URL when the page is live (unless it is Human Review
 * and the user chose the old version), else its mapped v0 URL. A page with no
 * v1 routes yet opens its v0 home (see `pageHomeParams`), filled from the same
 * params. Params are raw values and are encoded here. Null when the page has
 * neither v1 routes nor a home, the pattern is not one of a declared page's
 * v1 routes, or a `:param` of the pattern used is missing or empty. Reads the preference when called, so it does not re-render on
 * its own. Before the session loads it uses the choice of the last user known
 * to this browser, as the switch does. In the one render where a newly
 * signed-in user is not yet synced to the store (a layout effect, before
 * paint), it can still give the previous user's choice; the switch masks it.
 *
 *   resolveUrl("UN05", "/:orgName/workflows/:id", { orgName, id })
 */
export function resolveUrl(
  page: PageKey,
  v1Pattern: string,
  params: Readonly<Record<string, string>>,
): string | null {
  return resolvePageUrl(
    page,
    v1Pattern,
    params,
    LIVE_REGISTRY.pages,
    context(),
  );
}

/**
 * The URL that opens `page` at its home, for a link with no v1 pattern (the
 * rail, search, menus): its v1 equivalent while the user gets v1, else the
 * v0 home. Null when the page has no home in this build or a param the home
 * needs is missing or empty. Reads the preference as resolveUrl does.
 *
 *   resolveHome("UN06", { orgName })
 */
export function resolveHome(
  page: PageKey,
  params: Readonly<Record<string, string>>,
): string | null {
  return resolvePageHome(page, params, LIVE_REGISTRY.pages, context());
}

/** The params `page`'s v0 home needs, e.g. `["orgName"]`; null when it has no home in this build. */
export function pageHomeParams(page: PageKey): string[] | null {
  const home = LIVE_REGISTRY.homes[page];
  return home ? paramNames(home) : null;
}
