import { useCommandPaletteShortcut } from "@v1/components/ui/menu";
import { useEffect, useRef } from "react";

/*
 * The search shortcuts (decision FrontendV1:GlobalSearchTrigger): ⌘K on a
 * Mac, Ctrl+K elsewhere (the command palette's own shortcut), and "/" when
 * the user is not typing in a field. Neither touches Ctrl/⌘+B, the rail's.
 */

/** Apple platforms use ⌘ for shortcuts. */
export function isApplePlatform(): boolean {
  return /Mac|iPhone|iPad|iPod/.test(globalThis.navigator?.platform ?? "");
}

/** The trigger's tooltip: "Search ⌘K or /" (Ctrl+K off Apple platforms). */
export function searchTooltip(apple: boolean = isApplePlatform()): string {
  return `Search ${apple ? "⌘K" : "Ctrl+K"} or /`;
}

/** The trigger's `aria-keyshortcuts`. */
export function searchKeyShortcuts(apple: boolean = isApplePlatform()): string {
  return `${apple ? "Meta+K" : "Control+K"} /`;
}

const EDITABLE =
  'input, textarea, select, [contenteditable]:not([contenteditable="false"]), [role="textbox"], [role="combobox"], [role="searchbox"]';

/** Whether a key press lands where "/" types a character. */
export function isEditableTarget(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest(EDITABLE) !== null;
}

/**
 * Calls `onOpen` on ⌘K / Ctrl+K and on "/" outside editable fields. Mount it
 * once, beside the panel (the GlobalSearch component does).
 */
export function useGlobalSearchShortcut(onOpen: () => void): void {
  useCommandPaletteShortcut(onOpen);
  const latest = useRef(onOpen);
  latest.current = onOpen;
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.key !== "/" ||
        event.defaultPrevented ||
        event.isComposing ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        isEditableTarget(event.target)
      ) {
        return;
      }
      event.preventDefault();
      latest.current();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);
}
