import { cn } from "@v1/lib/cn";
import { SHELL_ICONS } from "@v1/lib/icons";
import {
  type JSX,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  useEffect,
  useId,
  useMemo,
  useState,
} from "react";
import {
  describedRowProps,
  MENU_INDICATOR_SLOT,
  MENU_LABEL,
  MENU_SEPARATOR,
  MenuCheck,
  MenuItemBody,
  type MenuItemOptions,
  menuItemClass,
} from "./item";

/*
 * A search box over a list of commands: the inside of SearchMenu and
 * CommandPalette. It follows the ARIA combobox pattern: focus stays in the
 * input, which points at the active row with `aria-activedescendant`; the
 * arrow keys move (wrapping, skipping disabled rows) and Enter runs the
 * active row. The surrounding popover or dialog handles Escape.
 */

/** One row. */
export type CommandItem = MenuItemOptions &
  Readonly<{
    /** Unique across the whole list, groups included. */
    id: string;
    label: string;
    /** Extra words the filter matches, e.g. an id or a synonym. */
    keywords?: readonly string[];
    disabled?: boolean;
    /** Shows a check before the label (a selected filter value). */
    checked?: boolean;
    /** Runs when the row is chosen, before the list's own `onSelect`. */
    onSelect?: () => void;
  }>;

/** A titled set of rows. Groups with no matching rows are hidden. */
export type CommandGroup = Readonly<{
  id: string;
  heading?: string;
  items: readonly CommandItem[];
}>;

/** The rows: in `groups`, or one plain list in `items`. Exactly one. */
export type CommandRows =
  | Readonly<{ groups: readonly CommandGroup[]; items?: never }>
  | Readonly<{ items: readonly CommandItem[]; groups?: never }>;

/**
 * Who owns the query. Either the list keeps its own and filters locally
 * (`onQueryChange` optional, to listen), or the caller does: then
 * `onQueryChange` is required, because a set `query` with nobody to update it
 * would freeze the search box, and `filter={false}` (the caller filters, e.g.
 * a server search, and passes only the matching rows) with nobody listening
 * would never change the list.
 */
export type CommandQuery =
  | Readonly<{
      query?: undefined;
      onQueryChange?: (query: string) => void;
      /** Default true: hide rows whose label or keywords lack the query (ignoring case). */
      filter?: true;
    }>
  | Readonly<{
      /** The query, when the caller holds it. */
      query?: string;
      onQueryChange: (query: string) => void;
      filter?: boolean;
    }>;

/** Everything but the rows and the query. */
export type CommandBaseProps = Readonly<{
  /** The search box's accessible name, e.g. "Search actions". */
  label: string;
  placeholder?: string;
  /** Shown when no row matches. */
  emptyText?: string;
  /** Shows "Loading…" in place of the rows (and the empty text) while results load. */
  loading?: boolean;
  onSelect?: (item: CommandItem) => void;
  /** A row at the bottom, below the list (key hints in the palette). */
  footer?: ReactNode;
  /** Focus the input on mount. Default true. */
  autoFocus?: boolean;
  className?: string;
  /** Classes for the scrolling list. */
  listClassName?: string;
  /** Content at the end of the search row, e.g. a close button. */
  inputEnd?: ReactNode;
  /** Content between the search row and the list, e.g. a partial-failure notice. */
  banner?: ReactNode;
  /**
   * Shown in place of the rows while there are none (and not `loading`):
   * a skeleton, an error with a retry, a richer empty state. `emptyText`
   * is still announced, so give it the same message in words.
   */
  emptyContent?: ReactNode;
  /** Home and End move to the first and last row instead of the caret. Default false. */
  homeEndKeys?: boolean;
  /**
   * The rows answer an earlier query: they stay on screen and clickable, but
   * no row is active, so Enter waits for the next answer. Default false.
   */
  pending?: boolean;
}>;

export type CommandProps = CommandBaseProps & CommandRows & CommandQuery;

/** Whether `item` matches `query`: a case-insensitive substring of its label or a keyword. */
export function matchesQuery(item: CommandItem, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (needle === "") {
    return true;
  }
  return [item.label, ...(item.keywords ?? [])].some((text) =>
    text.toLowerCase().includes(needle),
  );
}

/** The groups left after filtering, without empty ones. */
export function filterGroups(
  groups: readonly CommandGroup[],
  query: string,
  filter: boolean,
): readonly CommandGroup[] {
  if (!filter) {
    return groups.filter((group) => group.items.length > 0);
  }
  return groups
    .map((group) => ({
      ...group,
      items: group.items.filter((item) => matchesQuery(item, query)),
    }))
    .filter((group) => group.items.length > 0);
}

/** The next enabled index from `from` in direction `step`, wrapping; -1 if none. */
export function nextEnabled(
  rows: readonly CommandItem[],
  from: number,
  step: 1 | -1,
): number {
  const count = rows.length;
  for (let offset = 1; offset <= count; offset++) {
    const index = (((from + step * offset) % count) + count) % count;
    if (!rows[index].disabled && !rows[index].loading) {
      return index;
    }
  }
  return -1;
}

const SearchIcon = SHELL_ICONS.search;

/** The search box and the list of rows. */
export function Command({
  groups,
  items,
  label,
  placeholder = "Search…",
  query: controlledQuery,
  onQueryChange,
  filter = true,
  emptyText = "No results",
  loading = false,
  onSelect,
  footer,
  autoFocus = true,
  className,
  listClassName,
  inputEnd,
  banner,
  emptyContent,
  homeEndKeys = false,
  pending = false,
}: CommandProps): JSX.Element {
  const id = useId();
  const listId = `${id}-list`;
  const [ownQuery, setOwnQuery] = useState("");
  const query = controlledQuery ?? ownQuery;
  const allGroups = useMemo(
    () => groups ?? [{ id: "items", items: items ?? [] }],
    [groups, items],
  );
  const visible = useMemo(
    () => filterGroups(allGroups, query, filter),
    [allGroups, query, filter],
  );
  const rows = useMemo(
    () => visible.flatMap((group) => group.items),
    [visible],
  );
  const [activeId, setActiveId] = useState<string | undefined>(undefined);

  // Keep the active row when it is still visible; otherwise the first enabled row.
  const activeIndex = useMemo(() => {
    const kept = rows.findIndex(
      (row) => row.id === activeId && !row.disabled && !row.loading,
    );
    return kept >= 0 ? kept : nextEnabled(rows, -1, 1);
  }, [rows, activeId]);
  const active =
    !loading && !pending && activeIndex >= 0 ? rows[activeIndex] : undefined;
  // DOM ids come from the row's position, not its id, which may hold spaces
  // (an IDREF cannot) or characters a selector would need escaped.
  const positions = useMemo(
    () => new Map(rows.map((row, index) => [row.id, index])),
    [rows],
  );
  const optionPrefix = `${id}-option-`;
  const optionId = (item: CommandItem) =>
    `${optionPrefix}${positions.get(item.id) ?? -1}`;
  const positionOf = (elementId: string) =>
    elementId.startsWith(optionPrefix)
      ? Number(elementId.slice(optionPrefix.length))
      : -1;

  useEffect(() => {
    if (!active) {
      return;
    }
    const element = document.getElementById(`${id}-option-${activeIndex}`);
    // happy-dom and older browsers have no scrollIntoView on every element.
    element?.scrollIntoView?.({ block: "nearest" });
  }, [active, activeIndex, id]);

  const setQuery = (next: string) => {
    if (controlledQuery === undefined) {
      setOwnQuery(next);
    }
    onQueryChange?.(next);
    setActiveId(undefined);
  };

  const choose = (item: CommandItem) => {
    if (item.disabled || item.loading) {
      return;
    }
    item.onSelect?.();
    onSelect?.(item);
  };

  // One click handler on the list, not one per row: a pointer click and the
  // click a screen reader sends to the active option both arrive here.
  const onListClick = (event: MouseEvent<HTMLElement>) => {
    const option = (event.target as Element).closest('[role="option"]');
    const index = option ? positionOf(option.id) : -1;
    if (index >= 0 && index < rows.length) {
      choose(rows[index]);
    }
  };

  // On the input, and on the list too in case assistive tech moves focus there.
  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    // Safari ends the composition before the confirming Enter's keydown,
    // which then has isComposing false but keyCode 229.
    if (event.nativeEvent.isComposing || event.keyCode === 229) {
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const next = nextEnabled(
        rows,
        activeIndex,
        event.key === "ArrowDown" ? 1 : -1,
      );
      if (next >= 0) {
        setActiveId(rows[next].id);
      }
    } else if (homeEndKeys && (event.key === "Home" || event.key === "End")) {
      event.preventDefault();
      const next =
        event.key === "Home"
          ? nextEnabled(rows, -1, 1)
          : nextEnabled(rows, 0, -1);
      if (next >= 0) {
        setActiveId(rows[next].id);
      }
    } else if (event.key === "Enter" && active) {
      event.preventDefault();
      choose(active);
    }
  };

  let status: string | null = null;
  if (loading) {
    status = "Loading…";
  } else if (rows.length === 0) {
    status = emptyText;
  }
  const showEmptyContent =
    !loading && rows.length === 0 && emptyContent !== undefined;

  return (
    <div
      data-slot="command"
      className={cn("ui:flex ui:min-h-0 ui:flex-col", className)}
    >
      <div className="ui:flex ui:items-center ui:gap-2 ui:border-b ui:border-border ui:px-3">
        <SearchIcon
          aria-hidden
          className="ui:size-4 ui:shrink-0 ui:text-muted-foreground"
        />
        <input
          data-slot="command-input"
          role="combobox"
          aria-label={label}
          aria-expanded={status === null}
          aria-controls={status === null ? listId : undefined}
          aria-autocomplete="list"
          aria-activedescendant={active ? optionId(active) : undefined}
          // biome-ignore lint/a11y/noAutofocus: a menu or palette opened to search should take the typing at once.
          autoFocus={autoFocus}
          autoComplete="off"
          spellCheck={false}
          placeholder={placeholder}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={onKeyDown}
          className="ui:h-10 ui:min-w-0 ui:flex-1 ui:border-0 ui:bg-transparent ui:font-sans ui:text-body-small ui:text-foreground ui:outline-none ui:placeholder:text-muted-foreground"
        />
        {inputEnd}
      </div>
      {banner}
      <div
        role="listbox"
        id={listId}
        // Focusable from script only; a mousedown anywhere in it is prevented,
        // so the pointer never takes focus from the search box.
        tabIndex={-1}
        onMouseDown={preventFocusLoss}
        onClick={onListClick}
        onKeyDown={onKeyDown}
        aria-label={label}
        // An empty listbox fails the accessibility scan; the status row speaks instead.
        hidden={status !== null}
        className={cn(
          "ui:min-h-0 ui:flex-1 ui:overflow-y-auto ui:p-1.5",
          listClassName,
        )}
      >
        {status === null &&
          visible.map((group, index) => (
            <CommandGroupView
              key={group.id}
              group={group}
              separated={index > 0}
              headingId={`${id}-group-${index}`}
              activeId={active?.id}
              optionId={optionId}
              onActivate={(item) => setActiveId(item.id)}
            />
          ))}
      </div>
      {/* Always mounted, so a change to "No results" is announced. */}
      <output
        className={cn(
          "ui:font-sans ui:text-body-small ui:text-muted-foreground",
          status === null || showEmptyContent
            ? "ui:sr-only"
            : "ui:block ui:px-3 ui:py-6 ui:text-center",
        )}
      >
        {status}
      </output>
      {showEmptyContent && (
        <div
          data-slot="command-empty"
          className="ui:min-h-0 ui:flex-1 ui:overflow-y-auto"
        >
          {emptyContent}
        </div>
      )}
      {footer && (
        <div
          data-slot="command-footer"
          className="ui:flex ui:items-center ui:gap-4 ui:border-t ui:border-border ui:px-3 ui:py-2 ui:font-sans ui:text-caption ui:text-muted-foreground"
        >
          {footer}
        </div>
      )}
    </div>
  );
}

type GroupViewProps = Readonly<{
  group: CommandGroup;
  separated: boolean;
  headingId: string;
  activeId: string | undefined;
  optionId: (item: CommandItem) => string;
  onActivate: (item: CommandItem) => void;
}>;

function CommandGroupView({
  group,
  separated,
  headingId,
  activeId,
  optionId,
  onActivate,
}: GroupViewProps): JSX.Element {
  const hasChecks = group.items.some((item) => item.checked !== undefined);
  return (
    <>
      {separated && <div aria-hidden className={MENU_SEPARATOR} />}
      {/* biome-ignore lint/a11y/useSemanticElements: a listbox may hold only options and groups; a fieldset is neither. */}
      <div role="group" aria-labelledby={group.heading ? headingId : undefined}>
        {group.heading && (
          <div id={headingId} className={MENU_LABEL}>
            {group.heading}
          </div>
        )}
        {group.items.map((item) => (
          <CommandOption
            key={item.id}
            item={item}
            id={optionId(item)}
            active={item.id === activeId}
            checkColumn={hasChecks}
            onActivate={onActivate}
          />
        ))}
      </div>
    </>
  );
}

type CommandOptionProps = Readonly<{
  item: CommandItem;
  id: string;
  active: boolean;
  /** Reserve the check slot, so labels line up in a group with checks. */
  checkColumn: boolean;
  onActivate: (item: CommandItem) => void;
}>;

/**
 * One `role="option"` row. Focus stays on the combobox input, so the row is
 * only focusable from script. The list prevents its mousedown, to keep the
 * input focused, and handles its click (`onListClick`).
 */
function CommandOption({
  item,
  id,
  active,
  checkColumn,
  onActivate,
}: CommandOptionProps): JSX.Element {
  const unavailable = item.disabled || item.loading;
  const activate = () => onActivate(item);
  return (
    <div
      id={id}
      role="option"
      tabIndex={-1}
      aria-selected={active}
      aria-checked={item.checked}
      aria-disabled={unavailable || undefined}
      aria-busy={item.loading || undefined}
      {...describedRowProps(id, item.description)}
      data-highlighted={active ? "" : undefined}
      data-disabled={unavailable ? "" : undefined}
      data-destructive={item.destructive || undefined}
      className={menuItemClass(item)}
      onMouseMove={unavailable || active ? undefined : activate}
    >
      <MenuItemBody
        icon={item.icon}
        shortcut={item.shortcut}
        description={item.description}
        destructive={item.destructive}
        loading={item.loading}
        rowId={id}
        indicator={
          checkColumn ? (
            <div className={MENU_INDICATOR_SLOT}>
              {item.checked && <MenuCheck />}
            </div>
          ) : undefined
        }
      >
        {item.label}
      </MenuItemBody>
    </div>
  );
}

function preventFocusLoss(event: MouseEvent<HTMLElement>): void {
  event.preventDefault();
}
