# Screen states

The states every v1 screen ships besides its content: loading, empty, no
results, error and no permission. **Every page composes its states from these;
a page never draws its own.** One pattern for the whole product means a new
user sees one product, not five. Import from
`@v1/components/patterns/screen-states`:

```tsx
import {
  EmptyState,
  ErrorPanel,
  ErrorState,
  LoadingCards,
  LoadingDetail,
  LoadingTable,
  NoPermission,
  NoResults,
  type StateAction,
} from "@v1/components/patterns/screen-states";
```

A read rendered with `QueryView` (`components/patterns/QueryView.tsx`) already
gets `LoadingDetail` and `ErrorState`, and `NoPermission` when its first
fetch is refused (403); pass `loading` for another layout.

| State | Component | Use it for |
| --- | --- | --- |
| Loading | `LoadingTable` | A table that is not a `DataTable` (`rows`, `columns`) |
| | `LoadingCards` | A grid of cards (`cards`) |
| | `LoadingDetail` | A detail panel or a section (`sections`) |
| Empty | `EmptyState` | Nothing exists yet: the page's copy and the create flow |
| | `NoResults` | Search or filters left no rows; "Clear search" |
| Error | `ErrorState` | A section failed: inline, above the content it concerns |
| | `ErrorPanel` | A page's own first load failed, so there is no content |
| No permission | `NoPermission` | A page the user may not open |

Every one carries its `STATE_TEST_IDS` id (`@v1/lib/testIds`), and so do
`DataTable`'s own loading rows and error. The E2E
five-state helper looks for `loading`, `empty`, `error` and `noPermission`;
`noResults` is for specs that query it directly.

## Rules

- **Loading is a skeleton, never a spinner inside a card.** Each loading
  layout is one status region named by `label` ("Loading projects").
- **One empty pattern.** A 56 badge in `primary-muted` with a 24 `primary`
  glyph, the title, a body up to 480 wide, centred, then the actions at 36:
  one primary `action`, and an optional outline `secondaryAction` before it.
  Omit `action` when the user may not take it.
- **Which error form.** `ErrorState` when part of a screen failed and the rest
  still stands: it sits above the content it concerns and has Retry.
  `ErrorPanel` when a page's first load failed and there is nothing to sit
  above: the empty pattern with an error glyph, the plain cause, and Retry as
  the primary action. `QueryView` renders an `ErrorState`, so a page
  whose only content is one read renders `ErrorPanel` itself on the first
  failure rather than using `QueryView`. A `DataTable` list (below) and a
  route gate, which stands in for the page before it draws (`RouteGate` and
  the entitlement gates), keep their inline error. Every error form is
  announced at once (`role="alert"`). A failed
  refresh keeps the data on screen; `QueryView` does that, and the query
  client toasts it.
- **Write the cause in plain language** ("We couldn't load your projects"),
  not a status code. Pass the request id to either form for support.
- **No permission removes actions, it does not disable them.** `NoPermission`
  has no action; its title and description default to the generic copy. On a
  page the user may open, remove the controls they may not use.
- **A list is a `DataTable`, which draws its own loading rows and error.**
  Pass it `loading` and `error`, its first load included, put `EmptyState`
  and `NoResults` in its `empty` and `noResults` slots, and pass `filtered`
  while a search or filter is on.
- Headings: the panel states (`EmptyState`, `NoResults`, `ErrorPanel`) are
  `h2`, under the page's `h1` in the context bar.
  `NoPermission` is the page's `h1`, since the gate draws it without the
  shell.
- **Unsupported width** is `UnsupportedWidth` in `@v1/shell` (below 1024 for
  Prompt Studio). It is not re-exported here: `components/patterns/` may not
  import `shell/`.

## Props

`StateAction` is `{ label: string; icon?: LucideIcon; onSelect: () => void }`.

| Component | Props |
| --- | --- |
| `EmptyState` | `icon`, `title`, `description`, `action?`, `secondaryAction?` |
| `NoResults` | `title`, `description`, `onClear` |
| `ErrorState` | `title`, `children?`, `requestId?`, `onRetry`, `retryLabel?`, `className?` |
| `ErrorPanel` | `title`, `description`, `requestId?`, `onRetry`, `retryLabel?` |
| `NoPermission` | `title?`, `description?` |
| `LoadingTable` | `label?`, `rows?`, `columns?` |
| `LoadingCards` | `label?`, `cards?` |
| `LoadingDetail` | `label?`, `sections?` |

## Against the design

- Title: the frame sets 18/26, which has no type token. It uses
  `section-title` (16/24), the closest role and the one the other v1 state
  panels use.
- Body: section 8 says 14/22, the drawn frame 14/20. It follows the frame,
  which is the `body` role.
- `ErrorState`'s fill is `muted`, as `InlineAlert`'s is: `destructive-muted`
  has no value yet.
- Skeleton bars: radius 4 and the bar colour are not tokens; see
  `components/ui/feedback/Skeleton.tsx`.

`screen-states.gallery.tsx` shows every state inside a page frame;
`markup.test.tsx` snapshots each and scans it in Light, Dark and Unstract.
In a build with `VITE_V1_DEV_ROUTES=true`, `/<org>/v1-demo-states` shows the
gallery with a switch for each theme.
