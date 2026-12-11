/*
 * The route registry data (UN-4271). Pure data: see the note in ./types.ts.
 *
 * A page is declared in PAGES once its v1 routes exist, and goes live when
 * its go-live task adds its key to REGISTERED_PAGES (D9). Going live, and
 * reverting it, is that one line.
 */

import type { PageKey, RegistryEntry } from "./types";

/** Every declared v1 page, live or not. */
export const PAGES: readonly RegistryEntry[] = [
  {
    // Platform (page 17): one page with five tabs. P3-T06 declares the
    // frame; Access (P3-T07), API keys (P3-T08) and the Audit log (P3-T09)
    // add their v0 routes as they land, and P3-T09 registers it.
    page: "UN17",
    v1Routes: [
      "/:orgName/settings/platform",
      "/:orgName/settings/platform/access",
      "/:orgName/settings/platform/api-keys",
      "/:orgName/settings/platform/defaults",
      "/:orgName/settings/platform/audit-log",
    ],
    replaces: ["/:orgName/settings/platform", "/:orgName/settings/triad"],
    access: "authenticated",
    toV0: {
      "/:orgName/settings/platform": "/:orgName/settings/platform",
      "/:orgName/settings/platform/access": "/:orgName/settings/platform",
      "/:orgName/settings/platform/api-keys": "/:orgName/settings/platform",
      "/:orgName/settings/platform/defaults": "/:orgName/settings/triad",
      "/:orgName/settings/platform/audit-log": "/:orgName/settings/platform",
    },
    toV1: {
      "/:orgName/settings/platform": "/:orgName/settings/platform",
      "/:orgName/settings/triad": "/:orgName/settings/platform/defaults",
    },
    toggle: false,
    distributions: ["oss", "cloud", "onprem"],
    registeredBy: "P3-T09",
  },
];

/** The pages users get as v1 (D9): a page's go-live task adds its key here. */
export const REGISTERED_PAGES: readonly PageKey[] = [];

/**
 * Development-only demo pages that prove the switch. Registered only in a
 * build with VITE_V1_DEV_ROUTES=true (the E2E image), never in a release.
 * Their v0 side is the stand-in rendered by routes/Router.jsx; DEMO-VIEWER
 * and DEMO-SEARCH have none, as nothing tests their v0 side beyond the
 * redirect.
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
  {
    // The document viewer's gallery (UN-4645), where its browser tests run.
    page: "DEMO-VIEWER",
    v1Routes: ["/:orgName/v1-demo-viewer"],
    replaces: ["/:orgName/v0-demo-viewer"],
    access: "authenticated",
    toV0: { "/:orgName/v1-demo-viewer": "/:orgName/v0-demo-viewer" },
    toV1: { "/:orgName/v0-demo-viewer": "/:orgName/v1-demo-viewer" },
    toggle: false,
    distributions: ["oss", "cloud", "onprem"],
    registeredBy: "P1-T21",
  },
  {
    // Global search, where its browser tests run.
    page: "DEMO-SEARCH",
    v1Routes: ["/:orgName/v1-demo-search"],
    replaces: ["/:orgName/v0-demo-search"],
    access: "authenticated",
    toV0: { "/:orgName/v1-demo-search": "/:orgName/v0-demo-search" },
    toV1: { "/:orgName/v0-demo-search": "/:orgName/v1-demo-search" },
    toggle: false,
    distributions: ["oss", "cloud", "onprem"],
    registeredBy: "P2-T10",
  },
];
