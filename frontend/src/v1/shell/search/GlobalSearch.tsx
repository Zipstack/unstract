import { type JSX, useState } from "react";
import { useLocation } from "react-router-dom";
import {
  GlobalSearchPanel,
  type GlobalSearchPanelProps,
} from "./GlobalSearchPanel";
import { GlobalSearchTrigger } from "./GlobalSearchTrigger";
import { useGlobalSearchShortcut } from "./shortcut";

export type GlobalSearchProps = Omit<
  GlobalSearchPanelProps,
  "open" | "onOpenChange"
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
 */
export function GlobalSearch({
  triggerClassName,
  ...panel
}: GlobalSearchProps): JSX.Element {
  const [open, setOpen] = useState(false);
  // The shell outlives its pages, so a new path (Back, Forward or any other
  // navigation) closes the panel; opening a result already closes it.
  const { pathname } = useLocation();
  const [openedOn, setOpenedOn] = useState(pathname);
  if (pathname !== openedOn) {
    setOpenedOn(pathname);
    setOpen(false);
  }
  useGlobalSearchShortcut(() => setOpen(true));
  return (
    <>
      <GlobalSearchTrigger
        onOpen={() => setOpen(true)}
        className={triggerClassName}
      />
      <GlobalSearchPanel {...panel} open={open} onOpenChange={setOpen} />
    </>
  );
}
