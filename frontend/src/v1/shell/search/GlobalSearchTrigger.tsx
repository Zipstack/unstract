import { IconButton } from "@v1/components/ui/button";
import { Tooltip } from "@v1/components/ui/overlay";
import { cn } from "@v1/lib/cn";
import { SHELL_ICONS } from "@v1/lib/icons";
import type { JSX } from "react";
import { searchKeyShortcuts, searchTooltip } from "./shortcut";

export type GlobalSearchTriggerProps = Readonly<{
  onOpen: () => void;
  /** The top bar's icon-button classes, so it matches the bell beside it. */
  className?: string;
}>;

/**
 * The top bar's search icon (NEW02, node 586:36), with the shortcuts in its
 * tooltip: "Search ⌘K or /" (Ctrl+K off Apple platforms). No search box sits
 * in the top bar; all typing happens in the panel.
 */
export function GlobalSearchTrigger({
  onOpen,
  className,
}: GlobalSearchTriggerProps): JSX.Element {
  return (
    <Tooltip content={searchTooltip()} side="bottom">
      <IconButton
        aria-label="Search"
        aria-keyshortcuts={searchKeyShortcuts()}
        aria-haspopup="dialog"
        icon={SHELL_ICONS.search}
        onClick={onOpen}
        className={cn(className)}
        data-slot="global-search-trigger"
      />
    </Tooltip>
  );
}
