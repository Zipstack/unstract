import { type ProductSource, Slot } from "@v1/lib/plugins";
import { type JSX, useCallback, useState } from "react";
import { useLocation } from "react-router-dom";
import {
  GlobalSearchPanel,
  type GlobalSearchPanelProps,
} from "./GlobalSearchPanel";
import { GlobalSearchTrigger } from "./GlobalSearchTrigger";
import { useGlobalSearchShortcut } from "./shortcut";

export type GlobalSearchProps = Omit<
  GlobalSearchPanelProps,
  "open" | "onOpenChange" | "products"
> &
  Readonly<{
    /** Classes for the trigger, e.g. the top bar's icon-button classes. */
    triggerClassName?: string;
  }>;

/**
 * Global search, ready for the top bar's `search` slot: the trigger, the
 * panel and the ⌘K / Ctrl+K and "/" shortcuts. Mount it once, in the shell,
 * passing the registry's `resolveUrl` from app/api.ts, as RouteGate does:
 *
 *   <AppShell search={<GlobalSearch resolveUrl={resolveUrl} />} … />
 *
 * The plugin filling `shell.search-products` supplies the Products group;
 * without one there is none.
 */
export function GlobalSearch({
  triggerClassName,
  ...panel
}: GlobalSearchProps): JSX.Element {
  const [open, setOpen] = useState(false);
  // The shell outlives its pages, so a new path closes the panel.
  const { pathname } = useLocation();
  const [openedOn, setOpenedOn] = useState(pathname);
  if (pathname !== openedOn) {
    setOpenedOn(pathname);
    setOpen(false);
  }
  const [products, setProducts] = useState<ProductSource>();
  // A source is a function, which a state setter would call as an updater.
  const onSource = useCallback(
    (source: ProductSource | undefined) => setProducts(() => source),
    [],
  );
  useGlobalSearchShortcut(() => setOpen(true));
  return (
    <>
      <GlobalSearchTrigger
        onOpen={() => setOpen(true)}
        className={triggerClassName}
      />
      <Slot
        id="shell.search-products"
        props={{ open, onSource }}
        fallback={null}
      />
      <GlobalSearchPanel
        {...panel}
        products={products}
        open={open}
        onOpenChange={setOpen}
      />
    </>
  );
}
