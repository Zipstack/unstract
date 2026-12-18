/*
 * The rail's destination ids and its stored state. No imports: the plugin
 * build check (scripts/v1-plugins.mjs) loads the registry, which reads
 * RAIL_DESTINATIONS from here, before dependencies are installed.
 */

/**
 * Every left-rail destination id, in rail order. RAIL_ICONS in lib/icons.ts
 * must give each one a glyph, and a plugin manifest's `rail` may name only these.
 */
export const RAIL_DESTINATIONS = [
  "prompt-studio",
  "agentic-studio",
  "workflows",
  "api-deployments",
  "etl-pipelines",
  "task-pipelines",
  "dashboard",
  "logs",
  "human-review",
  "llms",
  "vector-dbs",
  "embedding",
  "text-extractor",
  "connectors",
  "platform",
  "lw-dashboard",
  "lw-api-keys",
  "lw-playground",
  "lw-account",
  "hub-home",
  "hub-subscriptions",
  "hub-administration",
] as const;

export type RailDestination = (typeof RAIL_DESTINATIONS)[number];

/** v1's own key for the rail's expanded or collapsed state. */
export const RAIL_STORAGE_KEY = "unstract.v1.rail";

/** In px: on a viewport narrower than this the rail starts collapsed. */
const RAIL_NARROW_BELOW = 1280;

/** Matches a viewport narrower than RAIL_NARROW_BELOW (fractional widths included). */
export const RAIL_NARROW_QUERY = `(max-width: ${RAIL_NARROW_BELOW - 0.02}px)`;

export type RailState = "expanded" | "collapsed";

const DEFAULT_RAIL_STATE: RailState = "expanded";

function isRailState(value: unknown): value is RailState {
  return value === "expanded" || value === "collapsed";
}

/** Reads the stored state; any missing, unknown or unreadable value means "expanded". */
export function readRailState(
  storage: Pick<Storage, "getItem"> | null,
): RailState {
  if (!storage) {
    return DEFAULT_RAIL_STATE;
  }
  try {
    const stored = storage.getItem(RAIL_STORAGE_KEY);
    return isRailState(stored) ? stored : DEFAULT_RAIL_STATE;
  } catch {
    return DEFAULT_RAIL_STATE;
  }
}

/** Stores the state; storage that is absent or refuses the write is ignored. */
export function writeRailState(
  storage: Pick<Storage, "setItem"> | null,
  state: RailState,
): void {
  if (!storage) {
    return;
  }
  try {
    storage.setItem(RAIL_STORAGE_KEY, state);
  } catch {
    // Private mode or a full quota: the state simply does not persist.
  }
}
