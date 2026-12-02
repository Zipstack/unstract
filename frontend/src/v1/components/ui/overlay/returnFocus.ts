import { useCallback, useLayoutEffect, useRef } from "react";

// Focus return for overlays built on a Radix Dialog: back to whatever opened them.

const LAYER = "[role=menu], [role=listbox], [role=dialog], [role=alertdialog]";

// The openers focus came from when it first entered each layer.
const enteredFrom = new WeakMap<Element, HTMLElement[]>();

// The openers of the element that last had focus; they outlive its removal.
let trail: HTMLElement[] = [];

/** The control that opened a menu, listbox, popover or dialog, when markup names it. */
function controllerOf(layer: HTMLElement): HTMLElement | null {
  const controls =
    layer.ownerDocument.querySelectorAll<HTMLElement>("[aria-controls]");
  const names = (control: HTMLElement) =>
    control.getAttribute("aria-controls") === layer.id;
  return [...controls].find(names) ?? null;
}

/** `element`; each layer around it, its control first; then where focus entered those layers from. */
function openersOf(element: HTMLElement): HTMLElement[] {
  const chain = new Set([element]);
  const entries: HTMLElement[] = [];
  const layers = new Set<HTMLElement>();
  let layer = element.closest<HTMLElement>(LAYER);
  while (layer && !layers.has(layer)) {
    layers.add(layer);
    const control = controllerOf(layer);
    if (control) {
      chain.add(control);
    }
    chain.add(layer);
    entries.push(...(enteredFrom.get(layer) ?? []));
    layer = control?.closest<HTMLElement>(LAYER) ?? null;
  }
  return [...new Set([...chain, ...entries])];
}

function trackFocus({ target, relatedTarget }: FocusEvent): void {
  if (!(target instanceof HTMLElement)) {
    return;
  }
  const layer = target.closest(LAYER);
  if (layer && !enteredFrom.has(layer)) {
    const from =
      relatedTarget instanceof HTMLElement ? openersOf(relatedTarget) : trail;
    // Closed layers are dropped, so a chain of overlays keeps no removed nodes.
    enteredFrom.set(
      layer,
      from.filter((element) => element.isConnected),
    );
  }
  trail = openersOf(target);
}

/** A press on the page, plain rows included: only panels that stay open still count. */
function forgetControls({ target }: Event): void {
  if (target instanceof Element && !target.closest(LAYER)) {
    trail = trail.filter((element) => element.matches(LAYER));
  }
}

if (typeof document !== "undefined") {
  document.addEventListener("focusin", trackFocus);
  document.addEventListener("pointerdown", forgetControls, true);
}

/** The focused element, unless it is the page or a panel, where Radix parks focus. */
function placedFocus(): HTMLElement | null {
  const { activeElement: active, body } = document;
  const placed = active instanceof HTMLElement && active !== body;
  return placed && !active.matches(LAYER) ? active : null;
}

/** Where an overlay opening now should return focus. */
function currentOpeners(): HTMLElement[] {
  const active = placedFocus();
  // The trail is from when focus landed; a menu that is closing has lost its wiring.
  return active && active !== trail[0] ? openersOf(active) : trail;
}

/** Focuses `element` unless it is behind a modal; false when it does not take focus (gone, disabled). */
function takesFocus(element: HTMLElement): boolean {
  if (element.closest('[aria-hidden="true"]')) {
    return false;
  }
  element.focus();
  return document.activeElement === element;
}

/** Takes the controlled `open`; returns an `onCloseAutoFocus` that refocuses the first opener that takes focus. */
export function useReturnFocus(open: boolean): (event: Event) => void {
  const openers = useRef<HTMLElement[]>([]);
  const isOpen = useRef(open);
  // A layout effect runs before a menu or popover that opened the overlay unmounts.
  useLayoutEffect(() => {
    isOpen.current = open;
    if (open) {
      // Reopened before its close finished (chained confirms): the first openers still count.
      openers.current = [...new Set([...openers.current, ...currentOpeners()])];
    }
    // Unmounted while open: the close that follows is real.
    return () => {
      isOpen.current = false;
    };
  }, [open]);
  return useCallback((event: Event) => {
    // A late close from before a reopen: the reopened overlay keeps focus.
    if (isOpen.current) {
      event.preventDefault();
      return;
    }
    const stored = openers.current;
    openers.current = [];
    if (placedFocus() || stored.some(takesFocus)) {
      event.preventDefault();
    }
  }, []);
}
