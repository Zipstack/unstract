import { type RefObject, useCallback, useLayoutEffect, useRef } from "react";

// Focus return for overlays built on a Radix Dialog: back to whatever opened them.

const LAYER = "[role=menu], [role=listbox], [role=dialog], [role=alertdialog]";

// The openers focus came from when it first entered each layer.
const enteredFrom = new WeakMap<Element, HTMLElement[]>();

// The openers of the element that last had focus; they outlive its removal.
let trail: HTMLElement[] = [];

/** The control that opened a menu, listbox, popover or dialog, when markup names it. */
function controllerOf(layer: HTMLElement): HTMLElement | null {
  const doc = layer.ownerDocument;
  const controls = [...doc.querySelectorAll<HTMLElement>("[aria-controls]")];
  const control = controls.find(
    (element) => element.getAttribute("aria-controls") === layer.id,
  );
  // A menu with an id of its own is still labelled by its trigger.
  const label = layer.matches("[role=menu]")
    ? layer.getAttribute("aria-labelledby")
    : null;
  return control ?? doc.getElementById(label ?? "");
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

/** `element`'s openers; the trail, from when focus landed, if it is still there: a closing menu has lost its wiring. */
function trailFrom(element: EventTarget | null): HTMLElement[] {
  return element instanceof HTMLElement && element !== trail[0]
    ? openersOf(element)
    : trail;
}

function trackFocus({ target, relatedTarget }: FocusEvent): void {
  if (!(target instanceof HTMLElement)) {
    return;
  }
  const layer = target.closest(LAYER);
  if (layer && !enteredFrom.has(layer)) {
    // Closed layers are dropped, so a chain of overlays keeps no removed nodes.
    enteredFrom.set(
      layer,
      trailFrom(relatedTarget).filter((element) => element.isConnected),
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

/** The focused element, unless it is the page or one of the panels Radix focuses by itself. */
function placedFocus(panels: readonly HTMLElement[]): HTMLElement | null {
  const { activeElement: active, body } = document;
  const placed = active instanceof HTMLElement && active !== body;
  const parked = placed && active.matches(LAYER) && panels.includes(active);
  return placed && !parked ? active : null;
}

/** A popover's `onCloseAutoFocus`: after `own`, focus the user or page has moved elsewhere stays there. */
export function keepPlacedFocus(
  own?: (event: Event) => void,
): (event: Event) => void {
  return (event) => {
    own?.(event);
    const { target } = event;
    const around = target instanceof Element ? enteredFrom.get(target) : [];
    if (placedFocus(around ?? [])) {
      event.preventDefault();
    }
  };
}

/** Focuses `element` unless it is behind a modal; false when it does not take focus (gone, disabled). */
function takesFocus(element: HTMLElement): boolean {
  if (element.closest('[aria-hidden="true"]')) {
    return false;
  }
  element.focus();
  return document.activeElement === element;
}

/** What a close tries, first to last: the trigger that asked to open, then where focus was. */
function openersNow(
  opener: HTMLElement | null | undefined,
  kept: readonly HTMLElement[],
): HTMLElement[] {
  const active = placedFocus(kept);
  // Reopened before its close finished (chained confirms): the first openers still count.
  const before = active ? [] : kept;
  const now = trailFrom(active);
  return [...new Set([...(opener ? [opener] : []), ...before, ...now])];
}

/** Focuses the first opener that takes focus, unless the page has placed focus. */
function refocus(event: Event, openers: readonly HTMLElement[]): void {
  if (placedFocus(openers) || openers.some(takesFocus)) {
    event.preventDefault();
  }
}

/** Takes the overlay's `open`, and the trigger when it asked to open; returns an `onCloseAutoFocus` that refocuses the first opener that takes focus. */
export function useReturnFocus(
  open: boolean,
  opener?: RefObject<HTMLElement | null>,
): (event: Event) => void {
  const openers = useRef<HTMLElement[]>([]);
  const isOpen = useRef(open);
  // A layout effect runs before a menu or popover that opened the overlay unmounts.
  useLayoutEffect(() => {
    isOpen.current = open;
    if (open) {
      openers.current = openersNow(opener?.current, openers.current);
    } else if (opener) {
      opener.current = null;
    }
    // Unmounted while open: the close that follows is real.
    return () => {
      isOpen.current = false;
    };
  }, [open, opener]);
  return useCallback((event: Event) => {
    // A late close from before a reopen: the reopened overlay keeps focus.
    if (isOpen.current) {
      event.preventDefault();
      return;
    }
    const stored = openers.current;
    openers.current = [];
    refocus(event, stored);
  }, []);
}
