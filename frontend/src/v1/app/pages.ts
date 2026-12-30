/*
 * The component for each declared page, loaded on first render. Add a
 * page's line here when it is declared in PAGES; validate.test.ts fails if a
 * declared page has none.
 */

import type { PageKey } from "@v1/app/registry/types";
import { type JSX, type LazyExoticComponent, lazy } from "react";

type PageComponent = LazyExoticComponent<() => JSX.Element>;

export const PAGE_COMPONENTS: Readonly<
  Partial<Record<PageKey, PageComponent>>
> = {
  LW05: lazy(() =>
    import("@v1/pages/lw-account").then((m) => ({
      default: m.LlmWhispererAccountPage,
    })),
  ),
  "PORT-LW-MARKETPLACE": lazy(() =>
    import("@v1/pages/lw-marketplace").then((m) => ({
      default: m.LlmWhispererMarketplacePage,
    })),
  ),
  "PORT-SIGN-IN": lazy(() =>
    import("@v1/pages/landing").then((m) => ({ default: m.LandingPage })),
  ),
  "PORT-SET-ORG": lazy(() =>
    import("@v1/pages/set-org").then((m) => ({ default: m.SetOrgPage })),
  ),
  "PORT-LW-CHECKOUT": lazy(() =>
    import("@v1/pages/lw-checkout").then((m) => ({
      default: m.LlmWhispererCheckoutPage,
    })),
  ),
  AH02: lazy(() =>
    import("@v1/pages/hub").then((m) => ({ default: m.HubHomePage })),
  ),
  AH07: lazy(() =>
    import("@v1/pages/hub").then((m) => ({ default: m.HubSubscriptionsPage })),
  ),
  "DEMO-PAGE": lazy(() =>
    import("@v1/pages/demo").then((m) => ({ default: m.DemoPage })),
  ),
  "DEMO-REVIEW": lazy(() =>
    import("@v1/pages/demo").then((m) => ({ default: m.DemoReviewPage })),
  ),
  "DEMO-VIEWER": lazy(() =>
    import("@v1/pages/demo/viewer").then((m) => ({
      default: m.DemoViewerPage,
    })),
  ),
  "DEMO-LLMW": lazy(() =>
    import("@v1/pages/demo").then((m) => ({
      default: m.DemoLlmWhispererPage,
    })),
  ),
};
