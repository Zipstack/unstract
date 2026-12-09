/*
 * The manifests the cloud overlay copies in as `plugins/<id>/manifest.ts`,
 * and the route registry's rules for checking them. Apart from index.ts so the
 * route registry, which v0 loads eagerly, can read the manifests' page homes
 * without the slot runtime. A manifest may only `import type`, so loading them
 * all eagerly costs only their lazy loaders.
 */
import { DEMO_PAGES, PAGES, V0_HOMES } from "@v1/app/registry/entries";
import { patternProblem, patternsOverlap } from "@v1/app/registry/patterns";
import { homeProblem } from "@v1/app/registry/validate";
import type { PluginManifest, RouteRules } from "@v1/lib/plugins";

export const MANIFESTS: readonly PluginManifest[] = Object.values(
  import.meta.glob<PluginManifest>("./*/manifest.ts", {
    eager: true,
    import: "manifest",
  }),
);

/** How plugin routes and page homes are checked against the route registry. */
export const ROUTE_RULES: RouteRules = {
  // Demo pages count: an E2E build registers them.
  ossRoutes: [...PAGES, ...DEMO_PAGES].flatMap((page) => page.v1Routes),
  overlaps: patternsOverlap,
  patternProblem,
  ossHomes: Object.keys(V0_HOMES),
  homeProblem,
};
