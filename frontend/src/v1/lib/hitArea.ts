/**
 * Widens a 16px button's hit area to 24px without changing its drawn size:
 * an `after` box 4px past each edge, part of the button, so it takes the
 * clicks (the Combobox Clear and Chip remove buttons).
 */
export const HIT_AREA_24 = "ui:relative ui:after:absolute ui:after:-inset-1";
