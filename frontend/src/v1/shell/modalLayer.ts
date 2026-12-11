/**
 * True while a modal Radix layer is open: a modal dialog, or a modal menu
 * such as the Platform flyout or the account menu. Each sets
 * `pointer-events: none` on body until it closes, so one check covers both.
 * The shell's own shortcuts (the rail's Ctrl/⌘+B, search's ⌘K / Ctrl+K and
 * "/") stand down while one is open.
 */
export function underModalLayer(): boolean {
  return document.body.style.pointerEvents === "none";
}
