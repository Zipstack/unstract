import { SkeletonBlock } from "@v1/components/ui/feedback";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
  MenuButton,
} from "@v1/components/ui/menu";
import { cn } from "@v1/lib/cn";
import type { JSX, ReactNode } from "react";
import type { FacetConfig, FacetCounts, FacetOption } from "./types";

/** The counts one facet menu shows. */
export type FacetCountsView =
  | "loading"
  | "unavailable"
  | FacetCounts
  | undefined;

export type FacetFilterProps = Readonly<{
  config: FacetConfig;
  options: readonly FacetOption[];
  selected: readonly string[];
  onChange: (values: readonly string[]) => void;
  counts: FacetCountsView;
  /** Differs from its default: the chip takes the primary border. */
  active: boolean;
  /** Opens the menu on mount: the gallery's open-menu entries. */
  defaultOpen?: boolean;
}>;

// The radio value of the "All" row. A NUL cannot be an option value from a
// URL or a config, so it never collides with one.
const ALL = "\u0000all";

const numberFormat = new Intl.NumberFormat("en-US");

/** The labels of the selected values, or the "All" label when there are none. */
export function selectedLabels(
  config: FacetConfig,
  options: readonly FacetOption[],
  selected: readonly string[],
): readonly string[] {
  if (selected.length === 0) {
    return [config.allLabel ?? "All"];
  }
  return selected.map(
    (value) => options.find((o) => o.value === value)?.label ?? value,
  );
}

function CountSlot({
  counts,
  value,
}: Readonly<{ counts: FacetCountsView; value: string | null }>): ReactNode {
  if (counts === "loading") {
    return (
      <span aria-hidden className="ui:flex ui:shrink-0">
        <SkeletonBlock className="ui:h-3 ui:w-6" />
      </span>
    );
  }
  if (counts === undefined || counts === "unavailable") {
    return null;
  }
  const count = value === null ? counts.total : counts.values[value];
  if (count === undefined) {
    return null;
  }
  return (
    <span
      data-slot="facet-count"
      className="ui:shrink-0 ui:font-normal ui:text-muted-foreground ui:tabular-nums"
    >
      {numberFormat.format(count)}
    </span>
  );
}

function RowLabel({
  label,
  counts,
  value,
}: Readonly<{
  label: string;
  counts: FacetCountsView;
  value: string | null;
}>): JSX.Element {
  return (
    <span className="ui:flex ui:items-center ui:gap-4">
      <span className="ui:min-w-0 ui:flex-1 ui:truncate">{label}</span>
      <CountSlot counts={counts} value={value} />
    </span>
  );
}

/**
 * One facet chip (frame A01 1082:36): its label, the current value and a
 * chevron, opening a menu of values with optional counts (A02 1085:386).
 * Multi-value facets keep the menu open while values are ticked; a
 * single-value facet closes it on a pick. The "All" row clears the facet.
 */
export function FacetFilter({
  config,
  options,
  selected,
  onChange,
  counts,
  active,
  defaultOpen,
}: FacetFilterProps): JSX.Element {
  const allLabel = config.allLabel ?? "All";
  // The chip shows the first label and counts the rest ("Success +1"); its
  // name says them all ("Status: Success, Error"), and starts with the
  // visible label, so voice control finds it by what it shows.
  const labels = selectedLabels(config, options, selected);
  const [shown, ...rest] = labels;
  const toggle = (option: string, checked: boolean) =>
    onChange(
      checked ? [...selected, option] : selected.filter((v) => v !== option),
    );

  return (
    <DropdownMenu defaultOpen={defaultOpen}>
      <DropdownMenuTrigger asChild>
        <MenuButton
          aria-label={`${config.label}: ${labels.join(", ")}`}
          data-active={active || undefined}
          className={cn("ui:max-w-72", active && "ui:border-primary")}
        >
          <span className="ui:flex ui:min-w-0 ui:items-center ui:gap-1.5">
            <span>{config.label}</span>
            <span className="ui:truncate ui:font-normal ui:text-muted-foreground">
              {shown}
            </span>
            {rest.length > 0 ? (
              <span className="ui:font-normal ui:text-muted-foreground">
                {`+${rest.length}`}
              </span>
            ) : null}
          </span>
        </MenuButton>
      </DropdownMenuTrigger>
      {/* A menu may hold only items, so loading counts are aria-busy, not a status message. */}
      <DropdownMenuContent
        align="start"
        aria-busy={counts === "loading" || undefined}
        className="ui:min-w-56"
      >
        <DropdownMenuLabel>{config.label}</DropdownMenuLabel>
        {config.multiple ? (
          <>
            <DropdownMenuCheckboxItem
              checked={selected.length === 0}
              onSelect={(event) => event.preventDefault()}
              onCheckedChange={() => onChange([])}
            >
              <RowLabel label={allLabel} counts={counts} value={null} />
            </DropdownMenuCheckboxItem>
            {options.map((option) => (
              <DropdownMenuCheckboxItem
                key={option.value}
                checked={selected.includes(option.value)}
                onSelect={(event) => event.preventDefault()}
                onCheckedChange={(checked) =>
                  toggle(option.value, checked === true)
                }
              >
                <RowLabel
                  label={option.label}
                  counts={counts}
                  value={option.value}
                />
              </DropdownMenuCheckboxItem>
            ))}
          </>
        ) : (
          <DropdownMenuRadioGroup
            value={selected[0] ?? ALL}
            onValueChange={(next) => onChange(next === ALL ? [] : [next])}
          >
            <DropdownMenuRadioItem value={ALL}>
              <RowLabel label={allLabel} counts={counts} value={null} />
            </DropdownMenuRadioItem>
            {options.map((option) => (
              <DropdownMenuRadioItem key={option.value} value={option.value}>
                <RowLabel
                  label={option.label}
                  counts={counts}
                  value={option.value}
                />
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        )}
        {counts === "unavailable" ? (
          <p className="ui:m-0 ui:px-2 ui:pt-1.5 ui:pb-1 ui:text-caption ui:text-muted-foreground">
            Counts unavailable
          </p>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
