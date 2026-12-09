/*
 * v1's extension-point contract. Shell and pages render `<Slot>` from here.
 * The registry itself is built in `@v1/plugins`; `V1App` hands it down
 * through `PluginProvider`. With no provider, as in unit tests, every slot
 * shows its fallback.
 */
import { createContext, type ReactNode, useContext } from "react";
import type { makeSlot, SlotComponentProps } from "./Slot";
import type { SlotId } from "./types";

export {
  buildRegistry,
  type HomeProblem,
  type PatternProblem,
  PluginConflictError,
  type PluginRegistry,
  type RouteEntry,
  type RouteOverlap,
  type RouteRules,
} from "./registry";
export {
  makeSlot,
  type PluginErrorReporter,
  type SlotComponentProps,
} from "./Slot";
export type * from "./types";
export { GATE_SLOT_IDS } from "./types";

type SlotRenderer = ReturnType<typeof makeSlot>;

const SlotContext = createContext<SlotRenderer | null>(null);

export function PluginProvider({
  slot,
  children,
}: {
  slot: SlotRenderer;
  children: ReactNode;
}): ReactNode {
  return <SlotContext.Provider value={slot}>{children}</SlotContext.Provider>;
}

export function Slot<K extends SlotId>(p: SlotComponentProps<K>): ReactNode {
  const Render = useContext(SlotContext);
  return Render ? <Render {...p} /> : p.fallback;
}
