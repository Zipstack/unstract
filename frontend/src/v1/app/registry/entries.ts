/*
 * The route registry data (UN-4271). Pure data: see the note in ./types.ts.
 *
 * A page is declared in PAGES once its v1 routes exist, and goes live when
 * its go-live task adds its key to REGISTERED_PAGES (D9). Going live, and
 * reverting it, is that one line.
 */

import type { PageKey, RegistryEntry } from "./types";

/** Its host page fills a `page.hub-*` slot. */
function apiHubPage(
  page: PageKey,
  path: string,
  registeredBy: string,
): RegistryEntry {
  return {
    page,
    v1Routes: [path],
    replaces: [path],
    access: "authenticated",
    toV0: { [path]: path },
    toV1: { [path]: path },
    toggle: false,
    distributions: ["cloud"],
    registeredBy,
  };
}

/** Every declared v1 page, live or not. */
export const PAGES: readonly RegistryEntry[] = [
  {
    // Log in and Sign up; one URL, as other apps and the backend link to it.
    page: "PORT-SIGN-IN",
    v1Routes: ["/landing"],
    replaces: ["/landing"],
    access: "guest",
    toV0: { "/landing": "/landing" },
    toV1: { "/landing": "/landing" },
    toggle: false,
    distributions: ["oss", "cloud", "onprem"],
    registeredBy: "P2-T08",
  },
  {
    // `guest`: a session with a current organisation has nothing to choose, so
    // it goes into the app. The page sends a signed-out visitor to sign in.
    page: "PORT-SET-ORG",
    v1Routes: ["/setOrg"],
    replaces: ["/setOrg"],
    access: "guest",
    toV0: { "/setOrg": "/setOrg" },
    toV1: { "/setOrg": "/setOrg" },
    toggle: false,
    distributions: ["oss", "cloud", "onprem"],
    registeredBy: "P2-T08",
  },
  {
    // LLMWhisperer's My Account: its host page renders the page.lw-account
    // slot, which the cloud llmw plugin fills.
    page: "LW05",
    v1Routes: ["/llm-whisperer/:orgName/account"],
    replaces: ["/llm-whisperer/:orgName/account"],
    access: "authenticated",
    toV0: {
      "/llm-whisperer/:orgName/account": "/llm-whisperer/:orgName/account",
    },
    toV1: {
      "/llm-whisperer/:orgName/account": "/llm-whisperer/:orgName/account",
    },
    toggle: false,
    distributions: ["cloud"],
    registeredBy: "P7-T08",
  },
  {
    // LLMWhisperer's marketplace landing, at Tackle's static redirect URL and
    // the organisation's own; signed-out buyers start sign-up from it.
    page: "PORT-LW-MARKETPLACE",
    v1Routes: [
      "/llm-whisperer/marketplace-landing",
      "/llm-whisperer/:orgName/marketplace-landing",
    ],
    replaces: [
      "/llm-whisperer/marketplace-landing",
      "/llm-whisperer/:orgName/marketplace-landing",
    ],
    access: "public",
    toV0: {
      "/llm-whisperer/marketplace-landing":
        "/llm-whisperer/marketplace-landing",
      "/llm-whisperer/:orgName/marketplace-landing":
        "/llm-whisperer/:orgName/marketplace-landing",
    },
    toV1: {
      "/llm-whisperer/marketplace-landing":
        "/llm-whisperer/marketplace-landing",
      "/llm-whisperer/:orgName/marketplace-landing":
        "/llm-whisperer/:orgName/marketplace-landing",
    },
    toggle: false,
    distributions: ["cloud"],
    registeredBy: "P9-T04",
  },
  {
    // LLMWhisperer's custom plan checkout: hands the user to Stripe.
    page: "PORT-LW-CHECKOUT",
    v1Routes: ["/llm-whisperer/custom-checkout"],
    replaces: ["/llm-whisperer/custom-checkout"],
    access: "authenticated",
    toV0: {
      "/llm-whisperer/custom-checkout": "/llm-whisperer/custom-checkout",
    },
    toV1: {
      "/llm-whisperer/custom-checkout": "/llm-whisperer/custom-checkout",
    },
    toggle: false,
    distributions: ["cloud"],
    registeredBy: "P9-T04",
  },
  apiHubPage("AH02", "/verticals", "PA-T02"),
  apiHubPage("AH07", "/verticals/subscriptions", "PA-T07"),
];

/** The pages users get as v1 (D9): a page's go-live task adds its key here. */
export const REGISTERED_PAGES: readonly PageKey[] = [];

/**
 * Development-only demo pages that prove the switch. Registered only in a
 * build with VITE_V1_DEV_ROUTES=true (the E2E image), never in a release.
 * Their v0 side is the stand-in rendered by routes/Router.jsx; DEMO-VIEWER
 * has none, as nothing tests its v0 side beyond the redirect.
 */
export const DEMO_PAGES: readonly RegistryEntry[] = [
  {
    page: "DEMO-PAGE",
    v1Routes: ["/:orgName/v1-demo", "/:orgName/v1-demo/profiles"],
    replaces: ["/:orgName/v0-demo"],
    access: "authenticated",
    toV0: {
      "/:orgName/v1-demo": "/:orgName/v0-demo",
      "/:orgName/v1-demo/profiles": "/:orgName/v0-demo",
    },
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
    // Proves the LLMWhisperer shell.
    page: "DEMO-LLMW",
    v1Routes: ["/llm-whisperer/:orgName/v1-demo"],
    replaces: ["/llm-whisperer/:orgName/v0-demo"],
    access: "authenticated",
    toV0: {
      "/llm-whisperer/:orgName/v1-demo": "/llm-whisperer/:orgName/v0-demo",
    },
    toV1: {
      "/llm-whisperer/:orgName/v0-demo": "/llm-whisperer/:orgName/v1-demo",
    },
    toggle: false,
    distributions: ["cloud"],
    registeredBy: "P2-T03",
  },
];
