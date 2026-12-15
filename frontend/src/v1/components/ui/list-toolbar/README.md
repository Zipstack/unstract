# List toolbar

Search, facet filters, quick filters and sort for every v1 list (P1-T12,
UN-4347), with the state in the URL so a list can be shared and survives a
reload. The resource list pattern (P2-T04) puts it on the `DataTable`
(P1-T11), so the API below is a contract: add to it, do not rename it.

```tsx
import { DataTable } from "@v1/components/ui/data-table";
import {
  defineListState,
  ListToolbar,
  toOrdering,
  useListState,
} from "@v1/components/ui/list-toolbar";

// Module scope: one config per list, checked when it is declared.
const DEPLOYMENTS = defineListState({
  filters: {
    status: {
      label: "Status",
      multiple: true,
      allLabel: "All statuses",
      options: [
        { value: "success", label: "Success" },
        { value: "error", label: "Error" },
      ],
    },
    owner: { label: "Owner", allLabel: "Anyone" }, // values from the server
  },
  quickFilters: { failing: { label: "Failing only", set: { status: ["error"] } } },
  sorts: [
    { columnId: "lastRun", label: "Last run" },
    { columnId: "name", label: "Name" },
  ],
  defaultSort: { columnId: "lastRun", direction: "desc" },
});

function DeploymentList() {
  const list = useListState(DEPLOYMENTS);
  const { search, filters, sort, page, pageSize } = list.state; // typed from the config
  const query = useQuery(
    deploymentQueries.list({
      search,
      status: filters.status.length > 0 ? filters.status : undefined, // [] is "All": leave it out
      ordering: toOrdering(sort, { lastRun: "last_run_at" }), // column id → API field
      page,
      pageSize,
    }),
  );
  return (
    <DataTable
      label="API deployments"
      columns={columns}
      rows={query.data?.results ?? []}
      sort={list.state.sort}
      onSortChange={list.setSort}
      filtered={list.isFiltered}
      pagination={{
        mode: "server", page, pageSize, total: query.data?.count ?? 0,
        onPageChange: list.setPage, onPageSizeChange: list.setPageSize,
      }}
      toolbar={
        <ListToolbar
          list={list}
          label="API deployments"
          searchPlaceholder="Search deployments — name, owner or workflow"
          options={{ owner: owners }}
          counts={counts}
        />
      }
      …
    />
  );
}
```

## One source of truth

`useListState` is the only place v1 reads or writes list state in the URL.
The toolbar and the table both work from it:

- **Sort** lives in the URL alone. Give the table `sort={list.state.sort}`
  and `onSortChange={list.setSort}` (always controlled). The toolbar's sort
  menu writes the same value, so the menu and the header can never disagree.
  A list without a sort menu leaves `sorts` out; header sort still goes
  through the URL. A list with `sorts` must list every column the table can
  sort: `setSort` ignores any other column and logs a warning, since the URL
  would drop it.
- **Pagination**: server mode takes `page`, `pageSize`, `setPage` and
  `setPageSize` from the hook. The table's size menu must offer only the
  config's `pageSizes`: a list that sets `pageSizes` passes
  `pageSizeOptions: list.config.pageSizes` (the defaults already match).
  `setPageSize` ignores any other size and logs a warning, since the URL
  would drop it. Pagination brings a page past the end into range, so the
  `total` must be the count of the list on screen. Keep placeholder data to
  the same list with `previousPageOfList` (`@v1/services/page`), which keeps
  the previous page only across page and page size; placeholder data kept
  across a filter pairs an old total with a page Back just restored, and that
  page gets corrected away. A total of 0 is "no count yet": it is left
  alone. Client mode passes `resetKey: list.key`, which changes with search
  and filters, so the table goes back to page 1.
- **Filtered**: pass `list.isFiltered` as the table's `filtered`, so no rows
  shows `noResults`, not `empty`.
- **Server params**: `list.state` is typed from the config (`filters.status`
  is `("success" | "error")[]`); map it to the endpoint's own names. Empty
  arrays mean "All", so leave that parameter out. `toOrdering(sort, fields)`
  gives DRF's `ordering` (`-last_run_at`).

## Config (`defineListState`)

| Field | Type | Default | |
| --- | --- | --- | --- |
| `filters` | `Record<id, FacetConfig>` | `{}` | one chip each, in this order |
| `quickFilters` | `Record<id, { label, set }>` | `{}` | a toggle button that sets facets to fixed values |
| `sorts` | `{ columnId, label }[]` | none | the sort menu's fields, and every column the table can sort; a sort on any other column is dropped |
| `defaultSort` | `DataTableSort \| null` | `null` | |
| `defaultPageSize` | `number` | 25 | |
| `pageSizes` | `number[]` | 10, 25, 50, 100 | the sizes a URL may ask for; pass them as the table's `pageSizeOptions` |
| `prefix` | `string` | `""` | before every parameter name, for a page with two lists |

A facet (`FacetConfig`): `label`; `options` (`{ value, label }[]`, or leave
it out when the values come from the server and pass them as the toolbar's
`options`); `multiple` (checkboxes, default single-value radios); `allLabel`
(default "All"); `defaultValue` (what the list starts with and Clear goes
back to, default none).

`defineListState` throws on a facet id that is a reserved name (`q`,
`sort`, `page`, `pageSize`), repeated or empty option values, defaults a
facet does not offer, quick filters on unknown facets or with values a facet
does not offer, and a default sort or
page size the list does not offer. Declare configs at module scope: the hook
re-parses when the config object changes.

## The hook (`useListState`)

| Returns | |
| --- | --- |
| `state` | `{ search, filters, sort, page, pageSize }` as the URL holds it |
| `searchInput` | the search box's text, ahead of `state.search` while typing |
| `key` | a stable string of search and filters, for the table's `resetKey` in client mode. Not a query key: it leaves out sort, page and page size, so key a query on the whole `state` |
| `isFiltered` | search or a filter differs from the defaults |
| `activeQuickFilters` | quick filters whose values are all set |
| `setSearch`, `commitSearch` | typing reaches the URL 300 ms after the last key (`SEARCH_DEBOUNCE_MS`), at once on Enter or when emptied |
| `setFilter(id, values)` | values are typed per facet |
| `toggleQuickFilter(id)` | sets its values, or puts those facets back to their defaults when it is on; a page banner ("Show failing only") calls this too |
| `setSort`, `setPage`, `setPageSize` | |
| `clear()` | search and filters back to their defaults; sort and page size stay |

History: search replaces the current entry (typing is not a step back);
filters, quick filters, sort, page and page size push one, so Back undoes
them. Any change to search, filters or sort goes back to page 1. A page size
change keeps the first row on screen in view, as Pagination does: from page 3
at 25 rows, 50 rows goes to page 2. Pagination sends that page too, and the
two share one entry, so one Back restores both. Back, Forward or a
link that changes this list's parameters resets the box to the URL's search
and drops a search still waiting, even when only a filter changed. A change
to other parameters only (a drawer's `?id=`, a second list) leaves the box
and a waiting search alone.

When Back, Forward or a link changes the sort, the URL wins: a
`setPage(1)` made while that change renders is ignored. The DataTable sends
one (it goes to page 1 when its sort changes, from an effect), and following
it would push over the entry just restored and drop Forward. Any other page
still goes through, so Pagination can bring a pasted page past the end into
range. That correction comes from an effect, and a page asked for from a
child's effect replaces the entry instead of pushing one: pushed, Back would
land on the page past the end, which is corrected and pushed again, so Back
could never leave the list.

Writes from one hook compose, however many come before a render. Two
writers in the same handler do not: a second list (`prefix`) or a drawer's
own `setSearchParams` builds on the URL as it was rendered, so the later
write drops the earlier one. Change one list per handler, or open a drawer
in a handler of its own.

## URL format

```
?q=masa&status=success&status=error&owner=u1&sort=-lastRun&page=2&pageSize=50
```

- Values equal to their defaults are left out: a list at rest has a clean URL.
- Multi-value facets repeat the key, in the menu's order.
- An empty value is an explicit "none": `status=` is All on a facet whose
  default is not empty; `sort=` is no sort on a list with a default sort.
- `sort` is the column id, `-` first for descending.
- Parsing never throws. Unknown values, sorts, pages and page sizes are
  dropped, and a facet left with nothing valid falls back to its default.
- Parameters the list does not own (a drawer's `?id=`) are kept.

## Toolbar props (`ListToolbar`)

| Prop | Type | |
| --- | --- | --- |
| `list` | `ListStateHandle` | from `useListState` |
| `label` | `string` | what the list holds: names the landmark ("Search and filter API deployments") and the search box ("Search API deployments") |
| `searchPlaceholder` | `string` | default "Search {label}" |
| `options` | `{ [facet]: FacetOption[] }` | values of facets declared without `options` |
| `counts` | `ListCounts` | `{ state: "loading" }`, `{ state: "unavailable" }` or `{ state: "ready", facets: { status: { total, values } } }`; leave out for a list without counts |
| `dateRange` | `ReactNode` | the date-range control (P1-T19), after the facets |
| `actions` | `ReactNode` | at the row's end after sort (Logs: auto-refresh, Refresh) |
| `className` | `string` | on the root |

## Behaviour

- **Row**: search (340 wide), facet chips, quick filters, the date-range
  slot, then sort and `actions` at the end; it wraps on narrow screens.
  Controls are 32 tall, as every v1 field and button is (the frames draw 36).
- **Chip** (frame A01 1082:36): label, current value, chevron. Its value is
  the "All" label, the one value, or the first plus a count ("Success +1").
  Its accessible name lists every value ("Status: Success, Error"). A chip
  that differs from its default takes the primary border.
- **Menu** (frame A02 1085:386): the facet's name as an overline heading,
  an "All" row that clears the facet, then the values. Multi-value facets
  are checkbox rows and keep the menu open while values are ticked; single
  values are radio rows and close it. Values apply at once (no Apply).
- **Counts** (PB-T13) sit at each row's end, the total on the "All" row. A
  value without a count shows none. While loading, each row has a skeleton
  and the menu is `aria-busy`; when unavailable, the menu says "Counts
  unavailable" and works without them.
- **Quick filters** are toggle buttons (`aria-pressed`). One is on when every
  facet it sets holds exactly its values, so the chip and the button always
  agree, however the values got there.
- **Sort menu** (A01 1082:49): "Sort by" fields, then "Order" (ascending,
  descending). A new field starts ascending; the same field keeps its
  direction. With no sort, it shows "None" and the order rows are disabled.
- **Summary**: while anything narrows the list, a row under the toolbar has
  one removable chip per value ("Status: Error", "Search: masa") and "Clear
  filters". It is the "Active filters" group.

## Keyboard and screen readers

- The toolbar is a `search` landmark named "Search and filter {label}".
- Tab moves through search, each chip, quick filters, sort, then the
  summary's chips and Clear filters.
- On a chip: Enter, Space or Down opens its menu on the first row; Up and
  Down move, Space or Enter ticks a checkbox row (the menu stays open) or
  picks a radio row (it closes); Escape closes and returns focus to the chip.
- Escape in the search box clears it (`SearchField`); Enter applies the
  search at once.
- Removing a summary chip moves focus to the chip that takes its place, or
  the one before; when the last goes, or after Clear filters, focus goes to
  the search box.

## Gallery and tests

`list-toolbar.gallery.tsx` holds every variant and state: no filter, filters
active, several values, quick filter on, search only, the slots, the menu
with counts, loading counts and unavailable counts, single and multi-value
menus, and the toolbar on a `DataTable`. Entries keep their state in the URL,
so each names the URL it starts at (`route`) and renders inside the app's
router. Until the component gallery (P1-T01) lands, `markup.test.tsx`
snapshots each entry's markup into `__snapshots__/markup.md` and runs the
accessibility scan in Light, Dark and Unstract. `url.test.ts` covers the URL
round trip, `useListState.test.tsx` the hook (history, debounce, Back,
Clear, types), and `ListToolbar.test.tsx` the behaviour and keyboard.

## Built from

`SearchField` (form), `DropdownMenu`, `MenuButton` and the checkbox and
radio rows (menu), `Chip` (select), `Button` (button), `SkeletonBlock`
(feedback). URL access is React Router's `useSearchParams`.

## Not in this task

- A search box inside long facet menus (Owner): not in the spec.
- The date-range control itself (P1-T19), result counts in the table footer,
  "Clear search" in the no-results state, and grouping by sort (LLMs): the
  page or P2-T04.
