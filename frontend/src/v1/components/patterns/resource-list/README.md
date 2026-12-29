# Resource list

The one page pattern for every "list you can work" (P2-T04, UN-4319): API
Deployments, ETL and Task Pipelines, LLMs and the other profile lists,
Prompt Studio and Agentic Studio projects, Look-Ups, Workflows and Human
Review queues. Import from `@v1/components/patterns/resource-list`. The props
are a contract: add to them, do not rename them.

```tsx
// Module scope: the list's URL state, as the list toolbar's README declares it.
const DEPLOYMENTS = defineListState({ filters: { status: … }, sorts: [ … ] });

const list = useListState(DEPLOYMENTS);  // @v1/components/ui/list-toolbar
const query = useQuery(deploymentQueries.list({ ...list.state, … }));

<ResourceList
  title="API deployments"
  contextBar={ContextBar}          // from @v1/shell; see Context bar
  noun="API deployment"
  list={list}
  data={{ status: query.status, rows: query.data?.results, total: query.data?.count,
          error: query.error?.message, cause: query.error,
          refetch: () => void query.refetch() }}
  paging={{ mode: "server" }}
  columns={columns}                // DataTableColumn<Deployment>[], with priority
  getRowId={(d) => d.id}
  getRowLabel={(d) => d.name}
  getRowTone={(d) => (d.failing ? "failure" : "default")}
  rowActions={(d) => [
    { id: "logs", label: "View logs", changes: false, onSelect: … },
    { id: "edit", label: "Edit deployment", allowed: canEdit(session, d), onSelect: … },
  ]}
  drawer={{ title: (d) => d.name, content: (d) => <DeploymentDetail d={d} />,
            rowQuery: (id) => deploymentQueries.detail(id) }}
  create={{ allowed: canCreate(caps, "…"), dialog: (p) => <NewDeploymentDialog {...p} /> }}
  remove={{ allowed: (d) => canDeleteWorkflowOrDeployment(session, d, caps),
            confirm: () => ({ description: "Systems that post to its endpoint will get errors." }),
            run: (d) => deleteDeployment.mutateAsync(d.id) }}
  empty={{ title: "No API deployments yet", description: "An API deployment turns …" }}
  toolbar={<ListToolbar list={list} label="API deployments" … />}
  banner={failing > 0 ? <FailingBanner … /> : null}
/>
```

## The page supplies, the pattern provides

| The page supplies | The pattern provides |
| --- | --- |
| `title`, `contextBar` (the shell's `ContextBar`), `noun`, `columns` (with `priority`), `getRowId`, `getRowLabel`, `getRowTone`, `renderExpanded` | the context bar's h1 and primary action, the table, row expansion in place, the failure tint |
| `rowActions`, with `allowed` and `changes` | one kebab per row (and right-click), Delete last; actions removed, never disabled |
| `drawer` | a row click opens it; its id lives in the URL (`?id=`), so it deep-links |
| `create` | the context bar's primary action and the empty state's, opening the page's dialog |
| `remove` | the destructive confirm, the blocked confirm with the server's reason, the success toast, closing that row's drawer |
| `list`, `data`, `paging`, `toolbar` | URL-held search, sort and page; server or browser paging; the five states |
| `access` | read-only chrome |
| `empty`, `noResults` | the empty and no-results states with the page's words |

## Props

| Prop | Type | |
| --- | --- | --- |
| `title` | `string` | the context bar's h1 and the table's label |
| `contextBar` | `ComponentType<{ title, actions? }>` | required: the shell's `ContextBar` from `@v1/shell` |
| `noun` | `string` | lower case, one of them: "New {noun}", "Delete {noun}" |
| `list` | `ResourceListState` | `useListState`'s handle; the pattern reads search, sort, page, page size, `isFiltered` and `config.pageSizes`, and calls `setSort`, `setPage`, `setPageSize` and `clear` |
| `data` | `{ status, rows, total?, error?, cause?, refetch }` | `status` is the list query's; `total` is required with server paging; `cause` is the query's error, so a 404 past the end can step back |
| `paging` | `{ mode: "server" }` or `{ mode: "client", limit, matchesSearch?, matchesFilters? }` | see Paging |
| `columns`, `getRowId`, `getRowLabel`, `getRowTone`, `renderExpanded`, `canExpand` | | as `DataTable` |
| `rowActions` | `(row) => ResourceRowAction[]` | a `MenuAction` plus `allowed` (false removes it) and `changes` (false keeps it when read-only) |
| `bulkActions` | as `DataTable` | adds selection; removed when read-only |
| `drawer` | `{ title, description?, badge?, content, actions?, size?, rowQuery? }` | `actions(row, { remove?, close })`; `remove` is there only when the user may delete the row |
| `create` | `{ allowed?, label?, dialog }` | `dialog({ open, onOpenChange })` |
| `remove` | `{ allowed?, label?, confirm, run, refusal?, blockedLink? }` | see Delete |
| `access` | `"full" \| "read-only" \| "none"` | default `full`; see States |
| `empty` | `{ title, description }` | required |
| `noResults` | `(search) => { title, description }` | default "Nothing matches “{search}”" |
| `toolbar`, `banner` | `ReactNode` | the list toolbar; the failing banner above it |
| `drawerParam` | `string` | default `id` |
| `pageSizeOptions` | `number[]` | default `list.config.pageSizes`, the only sizes `setPageSize` accepts |
| `testIdPrefix` | `string` | passed to the table |

## Behaviour

- **Quiet unless something is wrong.** The only saturated colour the pattern
  draws is the failure tint on a row (`getRowTone`) and whatever the page puts
  in `banner`. Destructive red stays in the menu's Delete and the confirm.
- **List state lives in the URL** through `list`, `useListState`'s handle:
  search, filters, sort, page and page size, so a shared link or a reload
  restores the list and Back undoes a change. The page puts `ListToolbar`
  in `toolbar` and reads `list.state` for its query. Sort is always
  controlled (`list.state.sort`, `list.setSort`), so the header and the
  toolbar's sort menu agree. The table pages from `list.state.page` and
  `pageSize` in both paging modes, and offers only `list.config.pageSizes`.
  The table is always told server paging, even in `client` mode, where the
  pattern slices the rows itself: the page stays in the URL, and the hook
  already goes back to page 1 when search or a filter changes, so the
  client table's `resetKey` (`list.key`) is not needed.
- **The drawer's `?id=` sits beside the list's parameters.** Opening and
  closing it keep them, and the toolbar treats only changes to its own
  parameters as outside changes, so the drawer coming and going never resets
  the search box. A link may carry both (`?q=masa&sort=-name&id=dep-4`).
  The list's parameter names must not include `drawerParam`.
- **Paging.** `server`: the endpoint searches, filters, sorts and pages from
  the list state, and `rows` is one page. `client`: the endpoint returns every
  row; the pattern searches (`matchesSearch`, default the row label, given the
  search trimmed and lower case), filters (`matchesFilters`), sorts (as the
  table does: text case-blind and numeric-aware, missing values last) and
  pages in the browser. It shows at most `limit` rows, the limit the page
  spec states: the first `limit` in the list's order. Search and filters
  reach every row the endpoint returned, so a row past the limit is found by
  searching for it; while more rows match than the limit, the footer says
  only the first `limit` are shown.
- **Selection** (with `bulkActions`) is held by the pattern. A deleted row
  leaves it. In client mode only selected rows the list shows (matching the
  search and filters, within the limit) reach `bulkActions`, as the table does
  with client pagination; hidden ones come back when the search clears, and
  `selectedRows` holds them on every page. Once none of the rows shown is
  selected (Clear selection, or the last one unticked), hidden ones are
  cleared too, so nothing stays selected out of sight. With server paging the table holds
  one page, so act on `selectedIds` (it spans pages); `selectedRows` holds
  only the loaded page's. Since the server's pages cannot say which held ids
  a new search hides, a change to the search or filters (`list.key`) starts
  the selection over.
- **Rows.** One kebab per row, which also opens on right-click. A row click
  (or Enter on it) opens the drawer. Row expansion is the table's.
- **Drawer.** Opening it pushes `?id=<row id>`, marked in the history state
  as this list's, so Back closes it; clicking the open row again pushes
  nothing. Closing goes back over that entry, so no dead entry is left; a
  drawer that arrived by link has no entry of ours, and closing it replaces
  the id away. One edge: a list write that replaces the drawer's entry while
  it is open (a search typed just before the row click, landing after its
  pause) drops the mark, so closing replaces too and one extra Back step is
  left. A row on the page opens at once. A row that is not (a deep link to
  another page) loads through `drawer.rowQuery`, with all its options
  (`select`, `retry`…); without one, or while the list still loads, the
  drawer shows a skeleton,
  then "{Noun} not found". A `rowQuery` that fails with a 404 `ApiError` says
  "not found" too, not an error with Retry. If the list failed, the drawer
  says it could not load, with Retry (`data.refetch`), as the row may well
  exist. The drawer is one element throughout, so a row
  that loads late fills it. It opens in a handler of its own, as the list
  toolbar requires of other URL writers.
- **Delete.** The destructive confirm, with `confirm(row)`'s description and
  consequence (default "This cannot be undone.") and `Delete {noun}`. It runs
  `run(row)` while the confirm shows busy. When `refusal(error, row)` returns
  a reason (default: a 409 `ApiError`'s message, as P2-T05 reads it), the
  blocked confirm shows the server's reason, with `blockedLink` when given.
  Any other failure stays in the confirm, worded by the app's `ConfirmHost`.
  While a delete runs, its drawer keeps showing the row and stops fetching
  it, so the list refresh `run` triggers never asks for the deleted row. On
  success: a toast, the row leaves the selection, and its drawer closes. `run` refreshes the list
  (invalidate the list query in the mutation).
- **A page past the end.** With server paging the backend answers a page past
  the end with a 404 and no count, e.g. after deleting the last page's only
  row, or from a pasted `?page=99`. When `data.cause` is that 404 on a page
  past the first, the list shows its skeleton, not the error, and moves to
  the last page of the count it last showed (page 1 if it has none),
  replacing the history entry. A 404 on page 1 shows the error. While a
  deleted row's drawer is still in the URL, the step waits for it to close.
- **Permissions** remove actions, never disable them: `allowed: false` on a
  row action, `remove.allowed(row)` false, `create.allowed` false.

## States

| State | When | What shows |
| --- | --- | --- |
| rest | rows | the table |
| loading | `data.status` `pending` | the table's skeleton rows |
| empty | no rows, nothing filtered | `EmptyState` with `empty`'s copy and the create action |
| no results | no rows while `list.isFiltered` | `NoResults` with Clear search (`list.clear()`) |
| error | `data.status` `error` | the table's `InlineAlert` with `data.error` and Retry (`data.refetch`) |
| no permission | `access` `read-only` | the list with create, Delete, selection and every action with `changes` not false removed |
| | `access` `none` | the context bar's title over `NoPermission` |

## Context bar

The page passes the shell's `ContextBar` (`contextBar={ContextBar}`, from
`@v1/shell`). A pattern may not import the shell, which imports patterns, so
the bar comes in as a prop; the pattern renders it with `title` and the
create action, and with the title alone when `access` is `none`. Inside the
shell it portals into the shell's bar; in a page's own test it renders in
place. The gallery and tests pass a stand-in drawn in place.

## Screen states

`EmptyState`, `NoResults`, `NoPermission` and the drawer's `LoadingDetail`
come from the screen-state kit (`patterns/screen-states`). The table's own
loading and error are `DataTable`'s skeleton and `InlineAlert`; a row the
drawer fetches itself goes through `QueryView`.

## Gallery and tests

`resource-list.gallery.tsx` is the reference implementation: a mock resource
(API deployments, frames A01 to A12) on `useListState` and `ListToolbar`
(`MOCK_LIST`: a status facet and three sorts) in every state, each entry with
the URL it starts at. `markup.test.tsx` snapshots each entry into
`__snapshots__/markup.md` and runs the accessibility scan in Light, Dark and
Unstract. `ResourceList.test.tsx` covers the states, permission removal, the
drawer's deep link, delete and blocked delete and the URL state;
`clientRows.test.ts` the browser paging.

## Built from

`DataTable` (data-table), `confirm` (dialog), `Drawer` (overlay), `Button`
(button), `InlineAlert` (feedback), `EmptyState`, `NoResults`,
`NoPermission` and `LoadingDetail` (screen-states), `QueryView` (patterns),
`toast` (lib/notify).
