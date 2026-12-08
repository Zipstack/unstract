import type {
  DataTableSort,
  DataTableSortDirection,
} from "@v1/components/ui/data-table";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  MenuButton,
} from "@v1/components/ui/menu";
import type { JSX } from "react";
import type { SortOption } from "./types";

export type SortMenuProps = Readonly<{
  sorts: readonly SortOption[];
  sort: DataTableSort | null;
  onSortChange: (sort: DataTableSort | null) => void;
}>;

const DIRECTIONS: readonly (readonly [DataTableSortDirection, string])[] = [
  ["asc", "Ascending"],
  ["desc", "Descending"],
];

function isDirection(value: string): value is DataTableSortDirection {
  return value === "asc" || value === "desc";
}

/**
 * The toolbar's sort control (frame A01 1082:49, "Sort · Last run"): the
 * field, then the direction. It reads and writes the same sort as the table's
 * headers, so the two never disagree. A new field starts ascending.
 */
export function SortMenu({
  sorts,
  sort,
  onSortChange,
}: SortMenuProps): JSX.Element {
  const current = sorts.find((s) => s.columnId === sort?.columnId);
  const direction = DIRECTIONS.find(([d]) => d === sort?.direction)?.[1];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <MenuButton
          aria-label={
            current && direction
              ? `Sort: ${current.label}, ${direction.toLowerCase()}`
              : "Sort: None"
          }
        >
          <span className="ui:flex ui:min-w-0 ui:items-center ui:gap-1.5">
            <span>Sort</span>
            <span className="ui:truncate ui:font-normal ui:text-muted-foreground">
              {current?.label ?? "None"}
            </span>
          </span>
        </MenuButton>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel>Sort by</DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={current?.columnId ?? ""}
          onValueChange={(columnId) =>
            onSortChange({
              columnId,
              direction: columnId === sort?.columnId ? sort.direction : "asc",
            })
          }
        >
          {sorts.map((option) => (
            <DropdownMenuRadioItem
              key={option.columnId}
              value={option.columnId}
            >
              {option.label}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuLabel>Order</DropdownMenuLabel>
        <DropdownMenuRadioGroup
          value={current ? (sort?.direction ?? "") : ""}
          onValueChange={(next) => {
            if (current && isDirection(next)) {
              onSortChange({ columnId: current.columnId, direction: next });
            }
          }}
        >
          {DIRECTIONS.map(([value, label]) => (
            <DropdownMenuRadioItem
              key={value}
              value={value}
              disabled={!current}
            >
              {label}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
