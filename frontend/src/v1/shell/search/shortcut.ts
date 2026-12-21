import { useCommandPaletteShortcut } from "@v1/components/ui/menu";
import { underModalLayer } from "@v1/shell/modalLayer";
import { useEffect, useRef } from "react";

/*
 * The search shortcuts: ⌘K on a Mac, Ctrl+K elsewhere (the command palette's own shortcut), and "/" when
 * the user is not typing in a field. Neither touches Ctrl/⌘+B, the rail's.
 * Neither opens search over a modal dialog or menu: choosing a result there
 * would leave the page under it.
 */

/** Apple platforms use ⌘ for shortcuts; `platform` defaults to the browser's. */
export function isApplePlatform(
  platform: string = globalThis.navigator?.platform ?? "",
): boolean {
  return /Mac|iPhone|iPad|iPod/.test(platform);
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
 * Calls `onOpen` on ⌘K / Ctrl+K and on "/" outside editable fields, unless a
 * modal layer is open. Mount it once, beside the panel (the GlobalSearch
 * component does).
 */
export function useGlobalSearchShortcut(onOpen: () => void): void {
  const latest = useRef(onOpen);
  latest.current = onOpen;
  useCommandPaletteShortcut(() => {
    if (!underModalLayer()) {
      latest.current();
    }
  });
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.key !== "/" ||
        event.defaultPrevented ||
        event.isComposing ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        isEditableTarget(event.target) ||
        underModalLayer()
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
