import { Button } from "@v1/components/ui/button";
import { isComposing, SearchField } from "@v1/components/ui/form";
import { Chip } from "@v1/components/ui/select";
import { cn } from "@v1/lib/cn";
import { type JSX, type ReactNode, useLayoutEffect, useRef } from "react";
import {
  type FacetCountsView,
  FacetFilter,
  selectedLabels,
} from "./FacetFilter";
import { SortMenu } from "./SortMenu";
import type {
  FacetConfig,
  FacetConfigs,
  FacetOption,
  ListCounts,
  ListOptions,
  QuickFilterConfigs,
} from "./types";
import { defaultListState, sameValues } from "./url";
import type { ListStateHandle } from "./useListState";

export type ListToolbarProps<
  F extends FacetConfigs,
  Q extends QuickFilterConfigs<F>,
> = Readonly<{
  /** From `useListState`. */
  list: ListStateHandle<F, Q>;
  /** What the list holds ("API deployments"): names the toolbar and the search box. */
  label: string;
  /** Default "Search {label}". */
  searchPlaceholder?: string;
  /** Values for facets declared without `options` (owners from the server). */
  options?: ListOptions<F>;
  /** Counts on the facet menus (PB-T13). Leave out for a list without counts. */
  counts?: ListCounts<F>;
  /** The date-range control (P1-T19), after the facets. */
  dateRange?: ReactNode;
  /** Controls at the row's end, after sort (Logs: auto-refresh and Refresh). */
  actions?: ReactNode;
  className?: string;
}>;

type ActiveItem = Readonly<{
  key: string;
  label: string;
  remove: () => void;
}>;

function facetCounts(
  counts: ListCounts | undefined,
  id: string,
): FacetCountsView {
  if (!counts) {
    return undefined;
  }
  if (counts.state !== "ready") {
    return counts.state;
  }
  return (counts.facets as Record<string, FacetCountsView>)[id];
}

/**
 * The toolbar above every v1 list (P1-T12): search, facet chips, quick
 * filters, a date-range slot and sort on one row; under it, while anything
 * narrows the list, a summary of each active value with Clear. It reads and
 * writes the URL through `useListState`, which the `DataTable` shares.
 */
export function ListToolbar<
  F extends FacetConfigs,
  Q extends QuickFilterConfigs<F>,
>({
  list,
  label,
  searchPlaceholder,
  options,
  counts,
  dateRange,
  actions,
  className,
}: ListToolbarProps<F, Q>): JSX.Element {
  const { config, state } = list;
  const sorts = config.sorts ?? [];
  const searchRef = useRef<HTMLInputElement>(null);
  const summaryRef = useRef<HTMLFieldSetElement>(null);
  // After a summary chip is removed, the index of the chip to focus next.
  const refocus = useRef<number | null>(null);

  const facets = Object.entries(config.filters ?? {}) as [
    keyof F & string,
    FacetConfig,
  ][];
  const resting = defaultListState(config).filters as Record<
    string,
    readonly string[]
  >;
  const current = state.filters as Record<string, readonly string[]>;
  const runtimeOptions = (options ?? {}) as Record<
    string,
    readonly FacetOption[] | undefined
  >;
  const optionsOf = (id: string, facet: FacetConfig) =>
    facet.options ?? runtimeOptions[id] ?? [];

  const active: ActiveItem[] = [];
  if (state.search !== "") {
    active.push({
      key: "search",
      label: `Search: ${state.search}`,
      remove: () => list.setSearch(""),
    });
  }
  for (const [id, facet] of facets) {
    const selected = current[id] ?? [];
    if (sameValues(selected, resting[id] ?? [])) {
      continue;
    }
    const labels = selectedLabels(facet, optionsOf(id, facet), selected);
    if (selected.length === 0) {
      // "All" on a facet whose default narrows: removing it restores the default.
      active.push({
        key: `${id}:`,
        label: `${facet.label}: ${labels[0]}`,
        remove: () => list.setFilter(id, resting[id] as never),
      });
    }
    selected.forEach((value, i) => {
      const rest = selected.filter((v) => v !== value);
      active.push({
        key: `${id}:${value}`,
        label: `${facet.label}: ${labels[i]}`,
        // Removing the last value restores the default, not "All": the chip
        // took away a narrowing, it did not ask for every value.
        remove: () =>
          list.setFilter(
            id,
            (rest.length > 0 ? rest : (resting[id] ?? [])) as never,
          ),
      });
    });
  }

  useLayoutEffect(() => {
    const index = refocus.current;
    if (index === null) {
      return;
    }
    refocus.current = null;
    const buttons =
      summaryRef.current?.querySelectorAll<HTMLButtonElement>(
        '[data-slot="chip"] button',
      ) ?? [];
    const next = buttons[Math.min(index, buttons.length - 1)];
    (next ?? searchRef.current)?.focus();
  });

  const removeAt = (index: number) => {
    refocus.current = index;
    active[index].remove();
  };

  const clearAll = () => {
    list.clear();
    searchRef.current?.focus();
  };

  const quickFilters = Object.entries(config.quickFilters ?? {});

  return (
    // biome-ignore lint/a11y/useSemanticElements: <search> has no implicit role in Safari before 17 or in the test DOM, so the landmark is given explicitly.
    <div
      role="search"
      aria-label={`Search and filter ${label}`}
      data-slot="list-toolbar"
      className={cn("ui:flex ui:flex-col ui:gap-3", className)}
    >
      <div className="ui:flex ui:flex-wrap ui:items-center ui:gap-3">
        <SearchField
          ref={searchRef}
          aria-label={`Search ${label}`}
          placeholder={searchPlaceholder ?? `Search ${label}`}
          value={list.searchInput}
          onValueChange={list.setSearch}
          onKeyDown={(event) => {
            // Enter that confirms an IME candidate is not a search.
            if (event.key === "Enter" && !isComposing(event)) {
              list.commitSearch();
            }
          }}
          className="ui:w-85 ui:max-w-full"
        />
        {facets.map(([id, facet]) => (
          <FacetFilter
            key={id}
            config={facet}
            options={optionsOf(id, facet)}
            selected={current[id] ?? []}
            onChange={(values) => list.setFilter(id, values as never)}
            counts={facetCounts(counts as ListCounts | undefined, id)}
            active={!sameValues(current[id] ?? [], resting[id] ?? [])}
          />
        ))}
        {quickFilters.map(([id, quick]) => {
          const pressed = list.activeQuickFilters.includes(
            id as keyof Q & string,
          );
          return (
            <Button
              key={id}
              variant="outline"
              aria-pressed={pressed}
              onClick={() => list.toggleQuickFilter(id as keyof Q & string)}
              className={cn(
                pressed &&
                  "ui:border-primary ui:bg-primary-muted ui:text-primary ui:not-disabled:hover:bg-primary-muted",
              )}
            >
              {quick.label}
            </Button>
          );
        })}
        {dateRange}
        {sorts.length > 0 || actions ? (
          <div className="ui:ms-auto ui:flex ui:items-center ui:gap-3">
            {sorts.length > 0 ? (
              <SortMenu
                sorts={sorts}
                sort={state.sort}
                onSortChange={list.setSort}
              />
            ) : null}
            {actions}
          </div>
        ) : null}
      </div>
      {active.length > 0 ? (
        <fieldset
          ref={summaryRef}
          aria-label="Active filters"
          className="ui:m-0 ui:flex ui:min-w-0 ui:flex-wrap ui:items-center ui:gap-2 ui:border-0 ui:p-0"
        >
          {active.map((item, index) => (
            <Chip
              key={item.key}
              label={item.label}
              onRemove={() => removeAt(index)}
            />
          ))}
          <Button variant="ghost" size="xs" onClick={clearAll}>
            Clear filters
          </Button>
        </fieldset>
      ) : null}
    </div>
  );
}
