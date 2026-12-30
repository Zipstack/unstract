import type { RailDestination } from "@v1/lib/rail";
import type { LucideIcon } from "lucide-react";
import type { ComponentType, ReactNode } from "react";

/*
 * Plugin manifests import from here with `import type`, so the build check in
 * scripts/v1-plugins.mjs can load a manifest without bundling it. The runtime
 * lists below let the registry reject a value tsc never saw.
 */

/** Builds a cloud plugin can ship in. The public OSS build has no plugins. */
export const PLUGIN_DISTRIBUTIONS = ["cloud", "onprem"] as const;
export type PluginDistribution = (typeof PLUGIN_DISTRIBUTIONS)[number];
export type Distribution = "oss" | PluginDistribution;

/** Every extension point. Adding a slot is one line here. */
export const SLOT_IDS = [
  "prompt-studio.lookups",
  "prompt-studio.cloud-tools",
  "workflows.human-review",
  "account-menu.plan-billing",
  "shell.product-switcher",
  "shell.search-products",
  "platform.hitl-keys",
  "platform.hitl-settings",
  "dashboard.subscription-usage",
  "dashboard.attention-items",
  "route.entitlement",
  "route.platform-admin",
  "page.lw-account",
  "page.lw-marketplace",
  "page.lw-checkout",
  "page.hub-home",
  "page.hub-subscriptions",
] as const;
export type SlotId = (typeof SLOT_IDS)[number];

/**
 * Route gates: the filler renders `children` (the page) when the
 * user may see it, else its own screen. `route.entitlement` wraps every
 * signed-in page (cloud: onboarding, subscription, trial); its fallback is the
 * page. `route.platform-admin` wraps platform-admin pages; its fallback is
 * the no-permission state.
 */
export const GATE_SLOT_IDS = [
  "route.entitlement",
  "route.platform-admin",
] as const satisfies readonly SlotId[];
export type GateSlotId = (typeof GATE_SLOT_IDS)[number];

export type GateProps = Readonly<{ children: ReactNode }>;

/** One product global search can offer to open. */
export type ProductLink = Readonly<{
  id: string;
  name: string;
  /** The product's one-line description. */
  description?: string;
  /** Defaults to the product switcher's glyph. */
  icon?: LucideIcon;
  /** The product the user is in: shown, but it cannot be opened. */
  current?: boolean;
  /** It cannot be opened now, e.g. while another product is opening. */
  disabled?: boolean;
  /** Opens the product. */
  open: () => void;
}>;

/** The products matching a query, in the order to show them; [] for none. */
export type ProductSource = (query: string) => readonly ProductLink[];

/**
 * `shell.search-products` draws nothing: its filler calls `onSource` with the
 * products global search offers, again when they change, and with undefined
 * when it unmounts. `onSource` keeps its identity between renders.
 */
export type SearchProductsProps = Readonly<{
  /** The search panel is open: the time to read what the products need. */
  open: boolean;
  onSource: (source: ProductSource | undefined) => void;
}>;

/*
 * The props a filler receives; the host passes them. Page slots (`page.*`)
 * take no props: the filler is the whole page and its host page passes none.
 * Other non-gate slots are empty until the host that renders them adds the
 * fields it passes.
 */
export type SlotProps = {
  [K in SlotId]: K extends GateSlotId
    ? GateProps
    : K extends "shell.search-products"
      ? SearchProductsProps
      : Record<string, never>;
};

export type ComponentLoader<P> = () => Promise<{ default: ComponentType<P> }>;

export interface PluginRoute {
  path: string;
  load: ComponentLoader<Record<string, never>>;
}

export interface PluginManifest {
  id: string;
  distributions: readonly PluginDistribution[];
  slots?: { [K in SlotId]?: ComponentLoader<SlotProps[K]> };
  routes?: readonly PluginRoute[];
  /**
   * Left-rail destinations this plugin provides; the shell shows a
   * plugin-only destination only when one does.
   */
  rail?: readonly RailDestination[];
}
