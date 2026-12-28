import { Tooltip } from "@v1/components/ui/overlay";
import { cn } from "@v1/lib/cn";
import type { JSX } from "react";
import { Link } from "react-router-dom";
import type { Destination } from "./destinations";

/*
 * One rail destination (frames 1179:201 and 1179:241, dev spec § 9): 36 tall,
 * radius 8, an 18px icon 10 from the label. Collapsed, a 36 square with the
 * icon only; the label stays the accessible name and moves into the tooltip.
 */

/** The item's box; PlatformFlyout's trigger uses it too. */
export function railItemClass(expanded: boolean, active: boolean): string {
  return cn(
    "ui:flex ui:h-9 ui:shrink-0 ui:cursor-pointer ui:items-center ui:rounded-md ui:text-body-small ui:outline-none ui:focus-visible:focus-ring",
    expanded
      ? "ui:w-full ui:gap-2.5 ui:px-2.25 ui:text-left"
      : "ui:w-9 ui:justify-center",
    active
      ? "ui:bg-primary-muted ui:font-semibold ui:text-primary"
      : "ui:font-medium ui:text-sidebar-foreground ui:hover:bg-sidebar-accent",
  );
}

/** The item's name in either rail state: its label, then its badge if any. */
export function railItemName(item: Destination): string {
  return item.badge ? `${item.label} ${item.badge}` : item.label;
}

/** Icon, then (expanded) label and badge. */
export function RailItemBody({
  item,
  expanded,
}: Readonly<{ item: Destination; expanded: boolean }>): JSX.Element {
  const Icon = item.icon;
  return (
    <>
      <Icon aria-hidden className="ui:size-4.5 ui:shrink-0" />
      {expanded && (
        <>
          <span className="ui:truncate">{item.label}</span>
          {/* Foreground, as Badge: primary on primary-muted is under 4.5:1. */}
          {item.badge && (
            <span className="ui:shrink-0 ui:rounded-sm ui:bg-primary-muted ui:px-1.25 ui:py-0.5 ui:text-overline ui:font-semibold ui:tracking-wide ui:text-foreground">
              {item.badge}
            </span>
          )}
        </>
      )}
    </>
  );
}

/**
 * The item's tooltip in either rail state: its description, under its label
 * when collapsed. With no description, only the collapsed rail shows one: the
 * label. Disabled rather than dropped, so the trigger is never remounted and
 * keeps focus as the rail toggles.
 */
export function railItemTooltip(
  item: Destination,
  expanded: boolean,
): Readonly<{ content: string; title?: string; disabled: boolean }> {
  if (item.description) {
    return {
      content: item.description,
      title: expanded ? undefined : item.label,
      disabled: false,
    };
  }
  return { content: item.label, disabled: expanded };
}

export type RailItemProps = Readonly<{
  item: Destination;
  href: string;
  expanded: boolean;
  active: boolean;
}>;

/** A destination link, with its tooltip (railItemTooltip) to the right. */
export function RailItem({
  item,
  href,
  expanded,
  active,
}: RailItemProps): JSX.Element {
  return (
    <li className="ui:flex ui:justify-center">
      <Tooltip side="right" {...railItemTooltip(item, expanded)}>
        <Link
          to={href}
          aria-label={expanded ? undefined : railItemName(item)}
          aria-current={active ? "page" : undefined}
          className={railItemClass(expanded, active)}
        >
          <RailItemBody item={item} expanded={expanded} />
        </Link>
      </Tooltip>
    </li>
  );
}
