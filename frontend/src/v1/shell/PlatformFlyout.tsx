import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@v1/components/ui/menu";
import { Tooltip } from "@v1/components/ui/overlay";
import { cn } from "@v1/lib/cn";
import { DropdownMenu as RadixDropdownMenu } from "radix-ui";
import type { JSX } from "react";
import { Link } from "react-router-dom";
import {
  currentRow,
  type Destination,
  destinationHref,
  isActive,
  type UrlResolver,
} from "./destinations";
import { RailItemBody, railItemClass, railItemName } from "./RailItem";

// Rows 34 tall with a 16px icon, as AccountMenu's; each row is a router link.
const ROW =
  "ui:flex ui:h-8.5 ui:cursor-pointer ui:items-center ui:gap-2.5 ui:rounded-md ui:px-2.25 ui:text-body-small ui:font-medium ui:text-foreground ui:outline-none ui:focus-visible:focus-ring ui:data-highlighted:bg-accent";
const ROW_ACTIVE = "ui:bg-primary-muted ui:font-semibold ui:text-primary";

export type PlatformFlyoutProps = Readonly<{
  item: Destination;
  expanded: boolean;
  orgName: string;
  pathname: string;
  resolveUrl: UrlResolver;
}>;

/**
 * A rail item that opens its `menu` rows in a menu to its right, in either
 * rail state. Escape or a click outside closes it; focus returns to the item.
 */
export function PlatformFlyout({
  item,
  expanded,
  orgName,
  pathname,
  resolveUrl,
}: PlatformFlyoutProps): JSX.Element {
  const active = isActive(item, orgName, pathname);
  const current = currentRow(item.menu ?? [], orgName, pathname);
  return (
    <li className="ui:flex ui:justify-center">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Tooltip
            side="right"
            content={item.description}
            title={expanded ? undefined : item.label}
          >
            <button
              type="button"
              aria-label={expanded ? undefined : railItemName(item)}
              aria-current={active ? "page" : undefined}
              className={railItemClass(expanded, active)}
            >
              <RailItemBody item={item} expanded={expanded} />
            </button>
          </Tooltip>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          side="right"
          align="start"
          sideOffset={8}
          aria-label={item.label}
          className="ui:flex ui:w-67 ui:flex-col ui:gap-0.5"
        >
          {(item.menu ?? []).map((row) => {
            const Icon = row.icon;
            const isCurrent = row === current;
            return (
              <RadixDropdownMenu.Item
                key={row.id}
                asChild
                className={cn(ROW, isCurrent && ROW_ACTIVE)}
              >
                <Link
                  to={destinationHref(row, orgName, resolveUrl)}
                  aria-current={isCurrent ? "page" : undefined}
                >
                  <Icon aria-hidden className="ui:size-4 ui:shrink-0" />
                  {row.label}
                </Link>
              </RadixDropdownMenu.Item>
            );
          })}
        </DropdownMenuContent>
      </DropdownMenu>
    </li>
  );
}
