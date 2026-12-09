/*
 * The route registry data (UN-4271). Pure data: see the note in ./types.ts.
 *
 * A page is declared in PAGES once its v1 routes exist, and goes live when
 * its go-live task adds its key to REGISTERED_PAGES (D9). Going live, and
 * reverting it, is that one line.
 */

import type { PageHomes, PageKey, RegistryEntry } from "./types";

/** Every declared v1 page, live or not. */
export const PAGES: readonly RegistryEntry[] = [];

/** The pages users get as v1 (D9): a page's go-live task adds its key here. */
export const REGISTERED_PAGES: readonly PageKey[] = [];

/**
 * The v0 page each OSS page opens while it has no v1 routes (UN-4647): one
 * table for the rail, search and menus. UN01 (app shell) and UN19
 * (organisation switcher) have no route of their own, so no home. Cloud-only
 * pages (UN04, UN11, UN20, LW…) come from the cloud overlay's plugin
 * manifests (`pageHomes`), so an OSS build has none. A declared page's home
 * must be one of the v0 routes it `replaces`.
 */
export const V0_HOMES: PageHomes = {
  UN02: "/landing",
  UN03: "/:orgName/tools",
  UN05: "/:orgName/workflows",
  UN06: "/:orgName/api",
  UN07: "/:orgName/etl",
  UN08: "/:orgName/task",
  UN09: "/:orgName/dashboard",
  UN10: "/:orgName/logs",
  UN12: "/:orgName/settings/llms",
  UN13: "/:orgName/settings/vectorDbs",
  UN14: "/:orgName/settings/embedding",
  UN15: "/:orgName/settings/textExtractor",
  UN16: "/:orgName/settings/connectors",
  UN17: "/:orgName/settings/platform",
  UN18: "/:orgName/profile",
};

/**
 * Development-only demo pages that prove the switch. Registered only in a
 * build with VITE_V1_DEV_ROUTES=true (the E2E image), never in a release.
 * Their v0 side is the stand-in rendered by routes/Router.jsx.
 */
export const DEMO_PAGES: readonly RegistryEntry[] = [
  {
    page: "DEMO-PAGE",
    v1Routes: ["/:orgName/v1-demo"],
    replaces: ["/:orgName/v0-demo"],
    access: "authenticated",
    toV0: { "/:orgName/v1-demo": "/:orgName/v0-demo" },
    toV1: { "/:orgName/v0-demo": "/:orgName/v1-demo" },
    toggle: false,
    distributions: ["oss", "cloud", "onprem"],
    registeredBy: "P0-T03",
  },
  {
    // Shaped like Human Review: honours the old-version preference, and has
    // a v1-only sub-route that maps back to the nearest v0 route.
    page: "DEMO-REVIEW",
    v1Routes: ["/:orgName/v1-demo-review", "/:orgName/v1-demo-review/details"],
    replaces: ["/:orgName/v0-demo-review"],
    access: "authenticated",
    toV0: {
      "/:orgName/v1-demo-review": "/:orgName/v0-demo-review",
      "/:orgName/v1-demo-review/details": "/:orgName/v0-demo-review",
    },
    toV1: { "/:orgName/v0-demo-review": "/:orgName/v1-demo-review" },
    toggle: true,
    distributions: ["oss", "cloud", "onprem"],
    registeredBy: "P0-T03",
  },
];
