import {
  type ComponentLoader,
  type Distribution,
  PLUGIN_DISTRIBUTIONS,
  type PluginManifest,
  type PluginRoute,
  SLOT_IDS,
  type SlotId,
  type SlotProps,
} from "./types";

export class PluginConflictError extends Error {
  override name = "PluginConflictError";
}

export interface SlotEntry<K extends SlotId> {
  owner: string;
  load: ComponentLoader<SlotProps[K]>;
}

export interface RouteEntry extends PluginRoute {
  owner: string;
}

export interface PluginRegistry {
  distribution: Distribution;
  plugins: readonly string[];
  routes: readonly RouteEntry[];
  /** Page key -> v0 home pattern, from the offered plugins' `pageHomes`. */
  pageHomes: Readonly<Record<string, string>>;
  slot<K extends SlotId>(id: K): SlotEntry<K> | undefined;
}

/** True when some URL matches both route patterns. */
export type RouteOverlap = (a: string, b: string) => boolean;

/** Why a route pattern is not accepted, or null. */
export type PatternProblem = (pattern: string) => string | null;

/** Why `pattern` cannot be the v0 home of page key `page`, or null. */
export type HomeProblem = (page: string, pattern: unknown) => string | null;

/** How plugin routes are checked; the app passes the route registry's rules. */
export interface RouteRules {
  /** Route patterns of OSS pages; a plugin route may not overlap one. */
  ossRoutes?: readonly string[];
  /** Default: two paths overlap only when they are equal. */
  overlaps?: RouteOverlap;
  /** Default: a path must start with `/`. */
  patternProblem?: PatternProblem;
  /** Page keys OSS gives a v0 home; a plugin may not give one too. */
  ossHomes?: readonly string[];
  /** Default: the home must be a string `patternProblem` accepts. */
  homeProblem?: HomeProblem;
}

const samePath: RouteOverlap = (a, b) => a === b;

const absolute: PatternProblem = (pattern) =>
  pattern.startsWith("/") ? null : "must start with /";

function homeOf(patternProblem: PatternProblem): HomeProblem {
  return (page, pattern) => {
    if (typeof pattern !== "string") {
      return `${page}: home is ${typeof pattern}, not a route pattern`;
    }
    const problem = patternProblem(pattern);
    return problem ? `${page}: home ${pattern} ${problem}` : null;
  };
}

function fail(message: string): never {
  throw new PluginConflictError(message);
}

/*
 * tsc never sees a manifest the cloud overlay copies in, so its shape is
 * checked here at run time.
 */
function assertShape(
  m: PluginManifest,
  patternProblem: PatternProblem,
  homeProblem: HomeProblem,
): void {
  for (const [id, load] of Object.entries(m.slots ?? {})) {
    if (!(SLOT_IDS as readonly string[]).includes(id)) {
      fail(`${m.id} fills unknown slot ${id}`);
    }
    if (typeof load !== "function") {
      fail(
        `${m.id} fills slot ${id} with ${typeof load}, not a loader function`,
      );
    }
  }
  for (const [i, route] of (m.routes ?? []).entries()) {
    const path: unknown = route?.path;
    if (typeof path !== "string") {
      fail(`${m.id} route ${i} has no string path`);
    }
    if (typeof route.load !== "function") {
      fail(`${m.id} route ${path} has no load function`);
    }
    const problem = patternProblem(path);
    if (problem) {
      fail(`${m.id} route ${path} is not accepted: ${problem}`);
    }
  }
  assertHomes(m, homeProblem);
}

function assertHomes(m: PluginManifest, homeProblem: HomeProblem): void {
  const homes: unknown = m.pageHomes;
  if (homes === undefined) {
    return;
  }
  if (typeof homes !== "object" || homes === null || Array.isArray(homes)) {
    fail(`${m.id} pageHomes is not an object of page key -> pattern`);
  }
  for (const [page, pattern] of Object.entries(homes)) {
    const problem = homeProblem(page, pattern);
    if (problem) {
      fail(`${m.id} page home is not accepted: ${problem}`);
    }
  }
}

function assertDeclared(
  manifests: readonly PluginManifest[],
  patternProblem: PatternProblem,
  homeProblem: HomeProblem,
): void {
  const seen = new Set<string>();
  for (const m of manifests) {
    if (seen.has(m.id)) {
      fail(`plugin id ${m.id} is used twice`);
    }
    seen.add(m.id);
    if (m.distributions.length === 0) {
      fail(`${m.id} declares no distributions`);
    }
    for (const d of m.distributions as readonly string[]) {
      if (!(PLUGIN_DISTRIBUTIONS as readonly string[]).includes(d)) {
        fail(`${m.id} declares unknown distribution ${d}`);
      }
    }
    assertShape(m, patternProblem, homeProblem);
  }
}

type Collected = {
  slots: Map<SlotId, SlotEntry<SlotId>>;
  routes: RouteEntry[];
  pageHomes: Record<string, string>;
};

function collectHomes(
  manifests: readonly PluginManifest[],
  ossHomes: readonly string[],
): Record<string, string> {
  const owners = new Map<string, string>(ossHomes.map((p) => [p, "OSS"]));
  const pageHomes: Record<string, string> = {};
  for (const m of manifests) {
    for (const [page, pattern] of Object.entries(m.pageHomes ?? {})) {
      const taken = owners.get(page);
      if (taken) {
        fail(`the v0 home of ${page} is given by both ${taken} and ${m.id}`);
      }
      owners.set(page, m.id);
      pageHomes[page] = pattern;
    }
  }
  return pageHomes;
}

function collect(
  manifests: readonly PluginManifest[],
  ossRoutes: readonly string[],
  overlaps: RouteOverlap,
  ossHomes: readonly string[],
): Collected {
  const slots = new Map<SlotId, SlotEntry<SlotId>>();
  const owned: [path: string, owner: string][] = ossRoutes.map((path) => [
    path,
    "OSS",
  ]);
  const routes: RouteEntry[] = [];
  for (const m of manifests) {
    for (const [id, load] of Object.entries(m.slots ?? {})) {
      const slotId = id as SlotId;
      const taken = slots.get(slotId);
      if (taken) {
        throw new PluginConflictError(
          `slot ${slotId} is filled by both ${taken.owner} and ${m.id}`,
        );
      }
      slots.set(slotId, {
        owner: m.id,
        load: load as ComponentLoader<SlotProps[SlotId]>,
      });
    }
    for (const route of m.routes ?? []) {
      const taken = owned.find(([path]) => overlaps(path, route.path));
      if (taken) {
        const [path, owner] = taken;
        const what =
          path === route.path ? route.path : `${route.path} (overlaps ${path})`;
        throw new PluginConflictError(
          `route ${what} is defined by both ${owner} and ${m.id}`,
        );
      }
      owned.push([route.path, m.id]);
      routes.push({ ...route, owner: m.id });
    }
  }
  return { slots, routes, pageHomes: collectHomes(manifests, ossHomes) };
}

/**
 * The plugins, slots and routes one distribution offers. Throws
 * PluginConflictError when any distribution would have a slot filled twice,
 * a route defined twice, a plugin that declares nowhere to ship, a manifest
 * naming a slot or distribution that does not exist, a slot or route whose
 * loader is not a function, a route path `patternProblem` rejects, a page
 * home `homeProblem` rejects, or a page given a v0 home twice (by two
 * plugins, or by a plugin and OSS's `ossHomes`).
 *
 * Two routes clash when `overlaps` says some URL matches both. The app passes
 * the route registry's `patternsOverlap` and `patternProblem` (lib/ cannot
 * import app/), so params, case and splats count, and only patterns that
 * check can stay exact are let in.
 */
export function buildRegistry(
  manifests: readonly PluginManifest[],
  distribution: Distribution,
  {
    ossRoutes = [],
    overlaps = samePath,
    patternProblem = absolute,
    ossHomes = [],
    homeProblem = homeOf(patternProblem),
  }: RouteRules = {},
): PluginRegistry {
  assertDeclared(manifests, patternProblem, homeProblem);
  const inDistribution = (d: Distribution) =>
    manifests.filter((m) =>
      (m.distributions as readonly Distribution[]).includes(d),
    );
  for (const d of PLUGIN_DISTRIBUTIONS) {
    collect(inDistribution(d), ossRoutes, overlaps, ossHomes);
  }
  const offered = inDistribution(distribution);
  const { slots, routes, pageHomes } = collect(
    offered,
    ossRoutes,
    overlaps,
    ossHomes,
  );
  return {
    distribution,
    plugins: offered.map((m) => m.id),
    routes,
    pageHomes,
    slot: <K extends SlotId>(id: K) =>
      slots.get(id) as SlotEntry<K> | undefined,
  };
}
