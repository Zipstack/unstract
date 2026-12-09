import { IconButton } from "@v1/components/ui/button";
import { Tooltip } from "@v1/components/ui/overlay";
import { useMediaQuery } from "@v1/hooks/useMediaQuery";
import { cn } from "@v1/lib/cn";
import { SHELL_ICONS } from "@v1/lib/icons";
import { RAIL_NARROW_QUERY } from "@v1/lib/rail";
import { type RailStore, useRailStore } from "@v1/stores/rail";
import { Fragment, type JSX, useEffect, useId } from "react";
import { useLocation } from "react-router-dom";
import { useStore } from "zustand";
import type { StoreApi } from "zustand/vanilla";
import {
  destinationHref,
  isActive,
  type RailGroup,
  type UrlResolver,
} from "./destinations";
import { underModalLayer } from "./modalLayer";
import { PlatformFlyout } from "./PlatformFlyout";
import { RailItem } from "./RailItem";
import { SIDEBAR_ICON_BUTTON_CLASS } from "./sidebar";

export type RailProps = Readonly<{
  groups: readonly RailGroup[];
  orgName: string;
  resolveUrl: UrlResolver;
  /** For tests; defaults to useRailStore. */
  store?: StoreApi<RailStore>;
}>;

function isApple(platform: string): boolean {
  return /Mac|iPhone|iPad|iPod/.test(platform);
}

/** The toggle shortcut as its tooltip shows it: ⌘B on Apple platforms, Ctrl+B elsewhere. */
export function railShortcutLabel(platform: string): string {
  return isApple(platform) ? "⌘B" : "Ctrl+B";
}

/** ⌘ alone on Apple platforms, Ctrl alone elsewhere, as the tooltip says. */
function hasShortcutModifier(event: KeyboardEvent): boolean {
  const apple = isApple(globalThis.navigator?.platform ?? "");
  return apple
    ? event.metaKey && !event.ctrlKey
    : event.ctrlKey && !event.metaKey;
}

/**
 * The key that types "b", wherever the layout puts it. A layout with no
 * Latin letters (Cyrillic, Greek) is read by position instead.
 */
function isShortcutKey(event: KeyboardEvent): boolean {
  if (event.key.toLowerCase() === "b") {
    return true;
  }
  return event.code === "KeyB" && !/^[a-z]$/i.test(event.key);
}

/** True when B there belongs to text editing ("bold"), not to the rail. */
function isEditable(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    (target.matches("input, textarea, select") ||
      target.closest('[contenteditable]:not([contenteditable="false"])') !==
        null)
  );
}

/**
 * ⌘B on Apple platforms, Ctrl+B elsewhere, anywhere outside a text field
 * toggles the rail; a held key toggles once. It reads the physical B key, so
 * it works on any keyboard layout. A key another handler has already
 * claimed, or one pressed while a modal layer is open, is left alone (and
 * not prevented).
 */
function useToggleShortcut(toggle: () => void): void {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        !event.defaultPrevented &&
        hasShortcutModifier(event) &&
        !event.repeat &&
        !event.altKey &&
        !event.shiftKey &&
        isShortcutKey(event) &&
        !isEditable(event.target) &&
        !underModalLayer()
      ) {
        event.preventDefault();
        toggle();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [toggle]);
}

/**
 * The left rail (frames 1179:201 and 1179:241): a head row with the toggle,
 * then the destinations by group. Expanded (240) shows group labels, item
 * labels and badges; collapsed (60) shows icons with a rule between groups.
 */
export function Rail({
  groups,
  orgName,
  resolveUrl,
  store = useRailStore,
}: RailProps): JSX.Element {
  const state = useStore(store, (s) => s.state);
  const toggle = useStore(store, (s) => s.toggle);
  const setNarrow = useStore(store, (s) => s.setNarrow);
  const narrow = useMediaQuery(RAIL_NARROW_QUERY);
  useEffect(() => setNarrow(narrow), [narrow, setNarrow]);
  useToggleShortcut(toggle);

  const { pathname } = useLocation();
  const navId = useId();
  const groupId = useId();
  const expanded = state === "expanded";
  const action = expanded ? "Collapse sidebar" : "Expand sidebar";

  return (
    <div
      data-slot="rail"
      // Deliberate: the 1px right rule sits inside the 240/60 width, so expanded items measure 215 wide where the frames show 216.
      className={cn(
        "ui:flex ui:h-full ui:shrink-0 ui:flex-col ui:border-r ui:border-sidebar-border ui:bg-sidebar",
        expanded ? "ui:w-60" : "ui:w-15",
      )}
    >
      <div
        className={cn(
          "ui:flex ui:h-13 ui:shrink-0 ui:items-center ui:border-b ui:border-sidebar-border",
          expanded ? "ui:justify-end ui:pr-3.5 ui:pl-4" : "ui:justify-center",
        )}
      >
        <Tooltip
          side="right"
          title={action}
          content={railShortcutLabel(globalThis.navigator?.platform ?? "")}
        >
          <IconButton
            icon={SHELL_ICONS.railToggle}
            aria-label={action}
            aria-expanded={expanded}
            aria-controls={navId}
            onClick={toggle}
            className={cn(SIDEBAR_ICON_BUTTON_CLASS, "ui:[&>svg]:size-4.5")}
          />
        </Tooltip>
      </div>
      <nav
        id={navId}
        aria-label="Main"
        className={cn(
          "ui:flex ui:min-h-0 ui:flex-1 ui:flex-col ui:gap-1.5 ui:overflow-y-auto ui:py-3",
          expanded && "ui:px-3",
        )}
      >
        {groups.map((group, index) => {
          const labelId = `${groupId}-${group.id}`;
          return (
            <Fragment key={group.id}>
              {!expanded && index > 0 && (
                <hr className="ui:mx-1 ui:my-2 ui:h-px ui:shrink-0 ui:border-0 ui:bg-sidebar-border" />
              )}
              {expanded && (
                // 28 tall as in the frames: their 14px text box sits 10
                // below the top, so the overline's 16px line sits 9 below.
                <p
                  id={labelId}
                  className="ui:px-2.25 ui:pt-2.25 ui:pb-0.75 ui:text-overline ui:font-semibold ui:tracking-wide ui:text-sidebar-muted-foreground"
                >
                  {group.label}
                </p>
              )}
              <ul
                {...(expanded
                  ? { "aria-labelledby": labelId }
                  : { "aria-label": group.label })}
                className="ui:flex ui:flex-col ui:gap-1.5"
              >
                {group.items.map((item) =>
                  item.menu ? (
                    <PlatformFlyout
                      key={item.id}
                      item={item}
                      expanded={expanded}
                      orgName={orgName}
                      pathname={pathname}
                      resolveUrl={resolveUrl}
                    />
                  ) : (
                    <RailItem
                      key={item.id}
                      item={item}
                      href={destinationHref(item, orgName, resolveUrl)}
                      expanded={expanded}
                      active={isActive(item, orgName, pathname)}
                    />
                  ),
                )}
              </ul>
            </Fragment>
          );
        })}
      </nav>
    </div>
  );
}
