# Frontend v1

The v1 frontend, built alongside v0 (everything else under `src/`) until v0 is
retired. The full guide is the Frontend Developer Guide for v1 (UN-4378). The
rules below are enforced by tooling unless marked as convention, and so is the
"May import from" column, for code and for CSS in `styles/`. The "Holds" column
is convention.

## Rules

- **TypeScript only.** `.ts` / `.tsx`, `strict`, unused locals and parameters
  are errors, no explicit `any`. Besides code, v1 holds only styles (in
  `styles/`), Vite asset types, JSON and Markdown; any other file type is
  rejected, since Vite can load any file (`?worker`).
- **Nothing outside `src/v1`.** No v0 component, store, hook, helper, CSS or
  shim, and no symlinks. Import with `./` within a folder and `@v1/...` across
  folders; `../`, `/src/...` and `src/...` are never used.
- **v0 imports only the public entry**, `@v1` (`src/v1/index.ts`).
- **Imports must be readable.** Use a string literal, or a template whose fixed
  prefix names the folder (`` `@v1/pages/${name}/index.tsx` ``, allowed only in
  folders that may import everything). In v1, an import of a variable, a
  concatenation or a template whose prefix has no `/` is rejected, and so is a
  `..` after a wildcard or `${}`, and a file that does not parse. v0 is judged
  by what Vite can resolve: a template, glob or concatenation by the fixed
  text it starts with; a bare variable is left alone, since Vite cannot bundle
  it.
- **No PropTypes, no component style files, no antd** (package, shim or
  `ant-` class). Style files are any CSS language Vite knows (`.css`, `.scss`,
  `.pcss`, …); CSS asset references include `image-set()` strings. Global v1 styles live in `styles/` and are imported as
  `@v1/styles/...`, including from inside `styles/`.
- **Static assets live in `assets/`**, imported as `@v1/assets/...` (e.g.
  `@v1/assets/logo.svg?react`). v1 never uses v0's `src/assets/` (enforced);
  where an asset file sits under v1 is convention, not checked.
- **Lucide is the only icon library**, imported by canonical name
  (`LoaderCircle`, not the `Loader2` alias) from `lucide-react` itself.
  `scripts/check-v1-icons.mjs` enforces it by package name: any other package
  whose name contains `icon` or `lucide`, a listed set whose name does not
  (`react-feather`, `@mdi/*`, `@fortawesome/*`, flag sets), every alias the
  installed lucide-react declares, and namespace, default, subpath,
  `icons`-map and dynamic imports all fail lint:v1, and so does a stylesheet
  `@import` of an icon package. A set outside the name
  rule and the list is not caught; add it to the script's list. Shared glyphs
  come by role from `lib/icons.ts`; provider logos, product marks and flags
  from `components/ui/BrandMark`.

## Styling

- `ui:` on every utility: an unprefixed class renders with v0's theme whenever
  v0 already uses that class name, and silently does nothing otherwise. Merge
  with `cn` (`@v1/lib/cn`); `bun run tokens:v1` makes tokens.css from tokens.json.
- Modes `light`, `dark`, `unstract` (or `system`): the user chooses, stored per
  browser under `unstract.v1.theme`, applied as `data-theme` by `ThemeProvider`.
  Portals: `getPortalContainer()`; focus: `ui:focus-visible:focus-ring`; Geist
  Mono only for model output, JSON and token counts.
- `lint:v1` S1–S8: no inline style, raw colour (hex, functions, palette or
  named, in code and CSS) or pixel (any length inside `[…]` or in CSS, `vh`
  and `vw` included), `!important`, CSS import outside `app/` or `styles/`,
  selector outside `.v1` (a sibling combinator right after the root,
  `.v1 + x` or `& ~ x` nested directly in the root, counts),
  `prefers-color-scheme`, or a utility without `ui:` first (`hover:ui:flex`
  compiles to nothing). Code: `className` values and `cn()`/`cva()` class
  positions always (a cva variant name or choice is not a class), other
  strings when they look like a class list.
  Runtime geometry: `style` may set only custom properties (`"--page-aspect"`,
  typed by `lib/css-custom-properties.d.ts`) that classes read
  (`ui:aspect-(--page-aspect)`); a plain key or a variable fails. Pixel
  escape, CSS only: `/* v1-styles-allow: forced-colors outline */`.
- Known v0 rules that reach v1 (unlayered, so v1 loses without `!important`):
  - `scrollbar-color`, `::-webkit-scrollbar*`: the thumb stays light in dark.
  - `[data-radix-popper-content-wrapper] { z-index: 1500 !important }`.
  - `[data-sonner-toaster] { pointer-events: auto }`.
- v0's `svg.lucide` rule sits in its `base` layer, so any `ui:` class beats
  it: a lucide svg under a `span`, `p`, `label`, `li`, `a`, `td` or `th` that
  is not `.flex`/`.inline-flex`/`.grid` (v0 names, so `ui:inline-flex` does
  not exempt) gets `1em` and `inline-block` unless a class sets them. Its
  `size` prop is an attribute and loses, so size icons with `ui:size-*`.

## Feedback

- One notification entry point: `notify()` or `toast.success/error/warning/info`
  from `@v1/lib/notify`, which `services/` can reach too. The `Toaster` in
  `components/ui/feedback/` implements it; mount it once inside the v1 root.
  With no `Toaster` mounted, `notify()` only logs to the console (with the
  request id); nothing is shown or queued. `lint:v1` rejects sonner,
  react-hot-toast, react-toastify and notistack outside
  `components/ui/feedback/`, and there allows radix-ui only as a static named
  import that does not name `Toast` (Biome already rejects antd in v1).
- Errors are announced assertively, everything else politely. Toasts stack
  bottom-right (at most three), pause while hovered or focused, and F8 moves
  focus to them; pass `persistent` to keep one until it is dismissed. At the
  limit, timed toasts go before persistent ones; if all three are persistent
  the oldest goes. Reusing an `id` replaces a toast with a fresh one (new
  timer, announced again). A `requestId` is shown on the toast.
- A screen's states come from `components/patterns/screen-states/`, never
  drawn by the page, so the product has one pattern; its README says why. A
  component's own skeleton may be `QueryView`'s `loading`, carrying the kit's
  loading test id.
  `Spinner` sits only in buttons and running text.

## Charts

- Line, area, bar, stacked bar and sparkline live in `components/ui/chart/`;
  its README has the props, colour ramp, marker rule and text alternative.
  Colours come from `--chart-1`…`--chart-5` and the semantic tokens only.

## Tables

- Every list is a `DataTable` from `components/ui/data-table/`; its README has
  the column and prop contract. Do not build another table, sort header,
  selection bar or row menu.
- Columns carry a `priority` (1 to 4); the table drops them at the dev spec's
  breakpoints (1024, 1280, 1440). Pages set priorities, never their own
  breakpoints.

## Data display

- Cards, badges, status chips, run history, avatars, stat tiles, key-value lists, separators and scroll areas come from `components/ui/display/`; see its README.

## Code and data

- Code, JSON, diffs, Markdown, copy controls and code editors come from
  `components/ui/code/` (`CodeBlock`, `JsonView`, `DiffView`, `Markdown`,
  `CopyButton`, `CodeEditor`, `InlineCode`); its README lists every prop.
  Do not build another highlighter, JSON tree, diff or Markdown renderer.
- Mono text (IDs, token counts) is `<InlineCode variant="plain">`; the font
  comes only from the `font-mono` token. Syntax and diff colours are the
  `code-*` and `diff-*` tokens.
- `CodeEditor` uses Monaco from its default CDN, as v0 does. Never call
  `loader.config()` in v1: the loader is shared with v0.

## Selection inputs

- Dropdowns, searchable pickers, chip inputs and segmented switches come
  from `@v1/components/ui/select` (`Select`, `Combobox`, `MultiSelect`,
  `SegmentedControl`, and `Chip`, which lives in `components/ui/display/`
  and select re-exports); its README lists every prop and the keyboard.
  Do not build another dropdown, picker or chip input.
- Pick by list size: `Select` for a short, known list (under about 50
  options; it renders every one), `Combobox` for a long or server-loaded
  list (`loadOptions`), `MultiSelect` for several values, and
  `SegmentedControl` for 2 to 5 always-visible options.
- `Select`, `Combobox` and `MultiSelect` take `SelectOption`, and
  `SegmentedControl` takes `SegmentedOption`; the folder README lists their
  fields. A provider or connector logo goes in a `SelectOption`'s `leading`
  as `<ProviderLogo decorative … />` from `@v1/components/ui/BrandMark`.
- Inside `Field` they take its label, description, invalid and disabled
  state (a `SegmentedControl` is named by `aria-labelledby` on the Field's
  label); outside it, name them with `aria-label` or `aria-labelledby`.

## Toggles

- Checkboxes, switches, radio groups and sliders come from
  `components/ui/toggles/` (`Checkbox`, `Switch`, `RadioGroup` + `Radio`,
  `Slider`), imported from `@v1/components/ui/toggles`; its README lists
  every prop. Do not build another checkbox, radio, switch or slider.
- The mixed checkbox is controlled only: pass `checked="indeterminate"`.
- Every group and control has a name, and the props types require one
  (`label`, `aria-label` or `aria-labelledby`): a control without a visible
  label takes `aria-label`. A range slider's thumbs are named "Minimum" and
  "Maximum" unless `thumbLabels` is passed.
- Never put a toggle inside `Field`: Field's label points at an id the
  toggle does not read and names nothing. A `RadioGroup` never goes inside
  `Field`.

## Buttons and links

- Buttons, icon buttons, inline links, key chips and button groups come from
  `components/ui/button/` (`Button`, `IconButton`, `Link`, `Kbd`,
  `ButtonGroup`), imported from `@v1/components/ui/button`; its README lists
  every prop. New code uses these instead of styling its own `<button>`. A
  menu row's `shortcut` ("⌘D") stays the row's plain text, not a `Kbd`.
- Buttons come in four heights only (36, 32, 28, 24); icon buttons are 32,
  or 28 in dense rows.
- An `IconButton` needs `aria-label` or `aria-labelledby`, and the types
  require one.
- A loading `Button` keeps focus and ignores activation; do not swap it for a
  disabled one while work runs.

## Overlays

- Drawers, popovers, hover cards and tooltips come from
  `components/ui/overlay/` (`Drawer`, `Popover`, `HoverCard`, `Tooltip`),
  imported from `@v1/components/ui/overlay`; its README has the rules.
- A drawer traps focus and returns it; a popover takes focus without
  trapping it; a hover card and a tooltip never take it. Escape closes each.
- A tooltip holds text only; anything a user must reach goes in a popover.
- A new overlay (a dialog) builds on the shared parts there: the dim layer,
  `OverlayHeader`, `OverlayFooter`, `dismissGuards` and `useReturnFocus`.

## Dialogs

- Every dialog uses the shell in `components/ui/dialog/` (`Dialog`,
  `DialogContent`, `DialogHeader`, `DialogBody`, `DialogFooter`,
  `DialogCancel`); its README has the rules. Do not build another modal.
- Ask with `await confirm({ ... })` from `@v1/components/ui/dialog`, never
  `window.confirm`. It resolves true or false; `ConfirmHost`, beside each
  page, shows one at a time. A destructive confirm states the consequence;
  a blocked one states why and resolves false.
- Escape closes unless busy; an outside click closes unless busy or
  `dismissible={false}` (a destructive confirm). `beforeClose` guards unsaved
  changes. Focus returns to the opener.

## Text inputs

- Text controls come from `components/ui/form/` (`Input`, `Textarea`,
  `PromptTextarea`, `SearchField`, `SecretField`) inside a `Field`, which
  ties the label, helper and error text to the control. A control the Field
  cannot name with `<label for>` (a radiogroup) takes `labelId` from
  `useFieldControl` as `aria-labelledby`. A trigger that is itself the frame
  (a select) uses `fieldFrameVariants({ focus: "self" })`.
- A Field holds one form control. Every control under it that reads the
  Field's context takes the same id and description, and a control that does
  not read it (a native `<select>`) is left unlabelled. Give a min/max pair a
  Field each.
- A control's own `invalid`, `disabled` and `readOnly` win over its Field's.
- An overlay (Dialog, Popover, Menu) that can hold a `SearchField` must call
  `event.preventDefault()` in `onEscapeKeyDown` when
  `isEscapeClearTarget(event)` is true, so Escape clears the search before it
  closes the overlay.

## Data layer

- Server state goes through TanStack Query with the typed functions in
  `services/`; `services/README.md` has the contract. `V1App` mounts the one
  QueryClient (`app/query.ts`), which reports every failure.
- Render a read with `QueryView` (`components/patterns/`), which draws its
  screen states. A `useAppForm` form passes a failed save
  to `applyServerErrors()` (`components/patterns/form`), which maps it with
  `mapFieldErrors()` onto the fields on screen; other forms call
  `mapFieldErrors()` from `@v1/services/errors` directly.
- `lint:v1` rejects a string or template starting `/api/` or `/deployment/`,
  any import of axios or `@v1/services/http`, and any call to `fetch`,
  `XMLHttpRequest` or `EventSource`, outside `services/`,
  `plugins/<plugin>/services/`, `test/` and test files.

## Version switch and route registry

v0's router (`routes/Router.jsx`) wraps its routes in `VersionSwitch`, which
renders v1 for a URL whose page is live in the registry (`app/registry/`) and
v0 for everything else. v1 renders as its own tree (`app/V1App.tsx`), loaded
only when a v1 page first renders.

- **Declare** a page in `app/registry/entries.ts` (`PAGES`) with its v1 routes,
  the v0 routes it replaces, the mapping both ways and its `access` (see
  Session and guards), and add its component to `app/pages.ts`. Declared
  pages stay v0 for users. Page keys are `UN01`–`UN20`, `LW01`–`LW07` and
  `AH01`–`AH07` (the redesigned pages), `PORT-<NAME>` (a v0 page ported without a
  redesign, e.g. `PORT-LW-CHECKOUT`) and `DEMO-<NAME>` (dev-routes demos);
  upper-case letters and digits, hyphen-separated.
- **Register** it, in its go-live task only (D9), by adding its key to
  `REGISTERED_PAGES`. Its v0 URLs then redirect to v1; reverting is that line.
  v1 renders outside v0's `PersistentLogin` and `RequireAuth`, behind its own
  session and guards.
- `app/registry/validate.test.ts` fails CI on an invalid entry: overlapping
  patterns across pages, a v1 route and a different v0 route of one page that
  match the same URL (a page may keep its v0 URL), a route without a mapping
  to the other version, a page without a component, an unknown `access`, an
  `admin` page shipped to `oss`, a `public` route with a param other than
  `:orgName` or a splat, a page on `/landing` or `/setOrg` (the guard
  sends users there), or `toggle` on any page but Human Review (UN11, D14) and
  its demo stand-in. `llm-whisperer` and `verticals` are reserved first
  segments (`RESERVED_FIRST_SEGMENTS` in `app/registry/patterns.ts`, which
  `patterns.test.ts` keeps equal to `LLM_WHISPERER_PREFIX` and
  `API_HUB_PREFIX` in `lib/organizations.ts`), so the validator treats
  `/:orgName/...` as disjoint from `/llm-whisperer/...` and `/verticals/...`.
  It is a reservation by v0's cloud router, which serves both ahead of
  `/:orgName/`; the backend does not refuse an organisation of either name.
- Declared pages: `LW05`, LLMWhisperer's My Account (`/llm-whisperer/:orgName/account`, the v0 URL kept), cloud only, a host for the `page.lw-account` slot (see Plugins). The rail's My Account links to it. `AH02` and `AH07`, API Hub's Home (`/verticals`) and My Subscriptions (`/verticals/subscriptions`), cloud only, hosts for the `page.hub-home` and `page.hub-subscriptions` slots.
- Also declared: `PORT-LW-MARKETPLACE`, LLMWhisperer's marketplace landing (`/llm-whisperer/marketplace-landing` and `/llm-whisperer/:orgName/marketplace-landing`, the v0 URLs kept), `public`, cloud only, a host for the `page.lw-marketplace` slot; and `PORT-LW-CHECKOUT`, LLMWhisperer's custom plan checkout (`/llm-whisperer/custom-checkout`, the v0 URL kept), `authenticated`, cloud only, a host for the `page.lw-checkout` slot. Neither is in a shell.
- Human Review's old-version preference is per user, per browser, in
  localStorage (`unstract.v1.oldVersion.<userId>`). `setOldVersion(on)` sets
  it, and the switch then moves the user to the mapped screen without a
  reload. `unstract.v1.lastUser` lets a reload apply it before the session
  loads. Logout, and v0 finding the session ended, remove `lastUser`
  (`lib/browserStorage.ts`); the per-user `oldVersion` entries are kept. It
  can still name the previous user when neither has run, e.g. the session
  expired and the next page load starts on a v1 URL; until the session
  loads, that user's choice applies.
- The switch learns the user from whichever session loads: v0's (in
  `PersistentLogin`, on v0 routes) or v1's (on v1 routes). Until one has,
  it has only `unstract.v1.lastUser`, and with none `setOldVersion` returns
  false and changes nothing.
- `VITE_V1_DEV_ROUTES=true` (the E2E image, or `.env` locally) registers the
  demo pages (`/:orgName/v1-demo`, `/:orgName/v1-demo-review`, and their v0
  stand-ins `/:orgName/v0-demo…`), and the LLMWhisperer one
  (`/llm-whisperer/:orgName/v1-demo`, stand-in
  `/llm-whisperer/:orgName/v0-demo`), which renders in the LLMWhisperer
  shell. That v1 page is registered only in a cloud build; its v0 stand-in
  is routed in every dev-routes build, so elsewhere it stays on v0. It also
  renders declared pages as v1 before they go live: set
  `localStorage["unstract.v1.preview"] = '["UN05"]'`, then reload (it is
  read when the app loads).
- `VITE_DISTRIBUTION` (`oss` by default, `cloud` or `onprem`) selects
  the build's distribution; entries whose `distributions` omit it are ignored.
  An unknown value fails `vite build`. P0-T07's plugin manifest (UN-4286)
  reads the same variable. The cloud and on-prem image builds do not set it
  yet, so every image builds as `oss`: until P0-T07 wires them, an entry that
  lists fewer than all three distributions is not filtered correctly there.

## Session and guards

`V1App` loads the session once per page load and guards each page with it
(`app/session/`). v1 shares v0's cookies, so switching version never asks for
a login.

- Read it with `useSession()` from `@v1/lib/session`; a guest-only page has
  none. A `public` page reads it with `useOptionalSession()`, which gives
  `null` for a guest instead of throwing.
- Each registry entry's `access` picks its guard (`app/session/guard.ts`):
  `guest` (signed out only), `public`, `authenticated`, `admin` (not shipped
  to OSS, as in v0) or `platform-admin` (cloud's `route.platform-admin` slot
  decides; OSS denies it). A route with `:orgName` also needs that
  organisation to be current. On one without it (API Hub's, and LLMWhisperer's
  checkout and marketplace landing), a signed-in visitor's organisation is
  re-checked when the page opens and when the window gets focus. If another
  tab switched it, the page offers a reload until the user reloads. If the
  check fails, a dialog with Retry covers the page, which stays mounted.
- A `public` page renders for a guest, with no session and no gates, and for
  a signed-in visitor, on a URL that names no organisation. On a URL with
  `:orgName` it is guarded as an `authenticated` page, as v0's `RequireAuth`
  guards it: a guest goes to sign-in, and the organisation must be current. A
  signed-in visitor whose session load stops before the guard (no
  organisation, several and none chosen, access removed, or the 412 of an
  ended session) is still handled as on any page.
- Cloud's entitlement gates fill the `route.entitlement` slot around every
  signed-in page, a signed-in visit to a `public` page included.
- Permissions come from `lib/permissions.ts`. A page removes what the user
  may not do; it never shows it disabled.

## Shell

`shell/` is the v1 app shell (UN-4274): the top bar, the rail, the context bar
(Nav 2), the tab bar (Nav 3) and `<main>`, the only part that scrolls.

- **What mounts it.** `RouteGate` wraps a signed-in page in `AppShell` with
  the product `V1App`'s `shellProduct(entry)` picks: LLMWhisperer when every
  `v1Routes` pattern is `/llm-whisperer/:orgName` or below it, API Hub when
  every one is `/verticals` or below it, Document Studio when every one is
  `/:orgName` or below it. API Hub's URLs carry no organisation (D15); its
  shell takes the organisation from the session. A guest page, one outside
  these prefixes, or one whose routes span two of them gets `null` and
  renders without a shell; so does a `public` page, signed in or not, so
  its frame does not change with the session. The shell sits inside the gates, so a
  gate that withholds the page (cloud's entitlement screen, no permission)
  shows without the shell; the page's error boundary and loading state sit
  inside it, so a page error keeps the rail. `VersionSwitch` does not key the
  v1 tree by page, so the shell stays mounted (the same rail element) from
  one v1 page to the next; the page itself starts clean because
  its component changes, and a new pathname clears an error.
- **Products and their rails.** `shell/destinations.ts` declares each
  product (`DOCUMENT_STUDIO`, `LLM_WHISPERER`, `API_HUB`): its name, mark, rail
  groups and search source (see Search and notifications). Every LLMWhisperer destination (Dashboard, API Keys, Playground,
  My Account) and every API Hub one (Home, Subscriptions, Administration) is
  `plugin: true`, so it shows only when a plugin lists its id in the
  registry's `rail`; without the cloud plugins their rails are empty. A
  `staffOnly` destination (API Hub's Administration) shows only when the
  session's `user.isStaff` is true. API Hub's `mark` is null: the cloud
  product switcher draws it, and without one the top bar shows the name
  alone. A destination's `description` is optional: without one the expanded
  rail shows no tooltip and the collapsed rail's tooltip is the label alone,
  for a link or a flyout (`railItemTooltip` in `shell/RailItem.tsx`).
- **One active item.** The rail marks at most one item active: of those the
  pathname is under (by `v0Path`, `activeOn`, or a flyout row's), the one
  whose matching pattern has the most segments (`activeItemId`). So API
  Hub's Home (`/verticals`) is active on an API's pages but gives way to
  Subscriptions on `/verticals/subscriptions`.
- **Switching organisation keeps the product.** The organisation switcher
  lands on the same section in the new organisation, so an LLMWhisperer page
  lands on the same LLMWhisperer section (`landingPath` in
  `lib/organizations.ts`). An API Hub page keeps its section, as its URL has
  no organisation.
- **Two bars or three.** A page shows its title in a `ContextBar` (two bars:
  top bar and context bar) and, if it has tabs, adds a `TabBar` (three bars).
  The context bar keeps its 52 even when no page fills it; the tab bar takes
  room only while one is mounted.
- **`ContextBar`** (`title`, optional `icon` (a Lucide glyph before the
  title, as API Hub's top-level pages draw it), `back: { to, label }`,
  `subtitle`, `actions`) renders the page's `<h1>`, so a page in the shell has no `<h1>`
  of its own. **`TabBar`** (`label`, `tabs`, `value`, `onValueChange`) only
  draws the tabs; the page renders the selected tab's content and, where a
  tab is a route, drives `value` from the URL and navigates on change (see
  `pages/demo/`). Mount either anywhere in the page's tree; both portal into
  the shell's bars and leave them empty when the page unmounts. Inside the
  shell the last mounted `ContextBar` or `TabBar` wins; when it unmounts the
  one mounted before it shows again. Outside a shell (a page's own unit test)
  they render in place. While the next page's chunk loads after a move
  between two v1 pages, the rail and top bar stay, main shows the page's
  loading state, and the previous page's context bar and tab bar keep
  showing until the new page mounts its own: React hides the previous
  page's elements while the new one suspends, but not what it portalled
  into the bars (`app/VersionSwitch.test.tsx` pins this).
- **Sidebar tokens on the bars.** Anything drawn on a `ui:bg-sidebar`
  surface (the top bar, the rail, the context bar, the tab bar) uses
  `ui:text-sidebar-foreground`, `ui:text-sidebar-muted-foreground`,
  `ui:hover:bg-sidebar-accent` and `ui:border-sidebar-border`. The page
  tokens (`ui:text-foreground`, `ui:text-muted-foreground`,
  `ui:hover:bg-accent`, `ui:border-border`) are for `ui:bg-background` and
  `ui:bg-card` surfaces: the Unstract theme's bars are navy, so page tokens
  fail contrast there. A component whose defaults are page tokens needs an
  override on a bar, as the tabs get `TAB_ON_SIDEBAR_CLASS` in
  `shell/bars.tsx` and the bars' icon buttons `SIDEBAR_ICON_BUTTON_CLASS`
  from `shell/sidebar.ts`. A self-contained chip with its own fill (the
  organisation pill on `ui:bg-card`, Back on `ui:bg-muted`) keeps the
  tokens of that fill.
- **`UnsupportedWidth`** (`min`, default 1024) wraps a page's content and,
  below that width, shows a notice asking for a wider window instead.
- **The page owns no `<main>`.** Its outer element is a `<div>`; the shell
  pads main (`ui:px-8 ui:py-6`).
- **A page going live in the rail.** The page task adds
  `page: { key, pattern }` (its page key and v1 pattern, e.g.
  `{ key: "UN05", pattern: "/:orgName/workflows" }`) to its destination in
  `shell/destinations.ts`, or to its row in a flyout's `menu` (the Platform
  rows). The rail then links to the v1 URL through `resolveUrl`, which
  gives the mapped v0 URL while the page is not live (and the destination's
  or row's `v0Path` if the page is not declared). If the v1 pattern is not
  under its `v0Path`, add it to `activeOn` so the item shows as active
  there; for a row, that also makes the flyout's rail item (Platform)
  active. A pattern there may carry other params
  (`/:orgName/workflows/:id`): each takes any one segment, and the pattern
  counts for the pages below it too (see One active item).
- **Search and notifications.** `AppShell` takes `search` and
  `notifications` as nodes and the top bar renders them before the
  organisation pill, with a divider only when at least one is given and
  renders something (a node that renders `null` leaves no divider). The
  consumer owns the control and its state, e.g. a `Popover` whose
  `PopoverTrigger asChild` wraps an `IconButton` (`SHELL_ICONS.search` /
  `SHELL_ICONS.notifications`, styled with `SIDEBAR_ICON_BUTTON_CLASS` from
  `@v1/shell`), so the popover anchors to the trigger and returns focus to
  it. RouteGate passes `search`, the P2-T10 `GlobalSearch` over the shell
  product's `search` source, which greys out each result no v1 page or route
  can open yet. A product whose `search` is null gets no search: no trigger
  and no ⌘K or "/" shortcut. LLMWhisperer's and API Hub's are null until
  each has a `SearchSource`. Nothing passes
  `notifications` until P2-T11, so it does not show yet.
- **Plugin routes (R6).** `pluginRoutes()` stays unmounted: no plugin
  declares a route yet, and mounting them means teaching `VersionSwitch` to
  match them. The first plugin route's task does that.

## Folders and what each may import

Every folder may import from itself. Test files (`*.test.ts(x)`,
`*.spec.ts(x)`) may also import `test/`.

| Folder | Holds | May import from |
| --- | --- | --- |
| `index.ts` | Public entry: the version switch and its helpers | everything |
| `app/` | Entry, providers, router, route registry | everything |
| `components/ui/` | Core components | `lib/`, `styles/`, `assets/` |
| `components/patterns/` | Composites built from core components | `components/ui/`, `lib/`, `services/`, `stores/`, `hooks/`, `assets/` |
| `shell/` | Top bar, rail, context bar, tab bar | `components/ui/`, `components/patterns/`, `services/`, `stores/`, `hooks/`, `lib/`, `assets/` |
| `pages/<page>/` | One folder per target page | `components/ui/`, `components/patterns/`, `shell/`, `services/`, `stores/`, `hooks/`, `lib/`, `styles/`, `assets/`, `plugins/` — not other pages, `app/`, `test/` or the entry |
| `services/` | Typed service modules and the HTTP client; with a cloud plugin's `plugins/<plugin>/services/`, the only place a backend URL appears (see `services/README.md`) | `lib/` |
| `stores/` | Zustand stores | `lib/` |
| `hooks/` | Shared hooks | `lib/` |
| `lib/` | Pure helpers | — |
| `styles/` | Tokens and global v1 styles | `lib/`, `assets/` |
| `assets/` | Static files: icons, logos, images (and a generated icon map) | — |
| `plugins/` | The plugin loader (`index.ts`, which builds the registry); the cloud overlay copies plugin folders in beside it | everything |
| `test/` | Render helpers, fixtures, network mocks | everything |

## Plugins

`lib/plugins/` is the extension-point contract. Pages and the shell import `Slot` from `@v1/lib/plugins`. `plugins/index.ts` builds the registry from the manifests and exports `PluginSlot` and `pluginRoutes()`. `V1App` wraps the v1 tree in `PluginProvider` with `PluginSlot`; the shell takes `registry.rail`. Nothing adds `pluginRoutes()` to the v1 router yet: the first plugin route's task does (R6, see Shell). With no provider, as in unit tests, every slot shows its fallback.

- `types.ts` names every slot and its props. Adding a slot is one line there.
- A page slot holds a whole cloud-only page while plugins cannot add registry pages: OSS declares the page and a host page that renders only the slot, and the plugin fills it, title included. `page.lw-account` is LLMWhisperer's My Account (`LW05`, `pages/lw-account/`, filled by the cloud `llmw` plugin), and `page.hub-home` and `page.hub-subscriptions` are API Hub's Home and My Subscriptions (`AH02` and `AH07`, `pages/hub/`, filled by the cloud API Hub plugin); without a filler each says the page is not available in this build. `page.lw-marketplace` (`PORT-LW-MARKETPLACE`, `pages/lw-marketplace/`) and `page.lw-checkout` (`PORT-LW-CHECKOUT`, `pages/lw-checkout/`) are LLMWhisperer's marketplace landing and custom plan checkout, filled by the `llmw` plugin and falling back the same way; the marketplace filler also renders for a guest, so it reads the session with `useOptionalSession()`.
- A plugin is `plugins/<id>/manifest.ts` exporting `manifest` (`satisfies PluginManifest`), with `distributions` (`cloud`, `onprem`) and lazy `slots` and `routes`. The folder name is the id. A manifest may only `import type`: the build check loads it without bundling.
- A manifest's optional `rail` lists the left-rail destinations it provides (ids from `RAIL_DESTINATIONS` in `lib/rail.ts`). The registry's `rail` is their union over this distribution's plugins; the shell shows a plugin-only destination (Agentic Studio, Human Review, LLMWhisperer's Dashboard, API Keys, Playground and My Account, which the cloud `llmw` plugin provides, and API Hub's Home, Subscriptions and Administration, which the cloud API Hub plugin provides) only when it is there. The check fails on an unknown id or one two plugins declare, and `plugin-matrix.json` lists each plugin's `rail`.
- `<Slot id props fallback />` shows the fallback when no plugin fills the slot, silently. While a filler loads it shows `loading` if given, else the fallback; a route gate passes `loading` so the page does not show before the gate decides. A filler that fails to load or render shows `failed` if given, else the fallback (a route gate passes `failed`, so it never fails open), and is logged; outside a route gate or a page slot (`page.*`), which show their own error, it also raises an error notification; a page slot whose chunk is stale after a deploy reloads the page once, as `V1ErrorBoundary` does; each slot has its own error boundary. A failed load is reported once per slot until a load succeeds, and the slot waits 30 seconds (`SLOT_RETRY_MS`) before fetching the chunk again. A render error is reported each time a boundary catches one.
- `shell.search-products` draws nothing. Global search mounts it beside its panel, and the filler gets `open` (the panel is open) and calls `onSource` with a `ProductSource` (query to matching products), which becomes the Products group; without a filler there is no group. It works in every shell that mounts global search.
- `VITE_DISTRIBUTION` (`oss`, the default, `cloud` or `onprem`) picks the plugins the build offers. The frontend Dockerfile takes it as a build arg in both the `development` and `builder` stages, and `vite build` fails on any other value.
- Every build runs `scripts/v1-plugins.mjs`. It fails on a slot filled twice, two routes the router would match for the same URL (by two plugins, or by a plugin and a page in the v1 route registry, demo pages included; params, case and a final `*` count, and a `:param` first segment never takes the reserved `llm-whisperer` or `verticals`, via the registry's `patternsOverlap`) or a plugin with no distribution in any distribution, naming both owners. It writes `plugin-matrix.json` to the build output: the build's `distribution` and the plugins this build carries. The cloud overlay removes plugins outside the target distribution first, so the matrix of an OSS image is empty. `node scripts/v1-plugins.mjs` prints the matrix.
- `plugin-matrix.json` also has `distributions` (for `oss`, `cloud` and `onprem`, the ids among this build's manifests) and `plugins` (each one's distributions, slots and routes). In a built image only `distributions[distribution]` is meaningful: the overlay has already removed the other distributions' plugins.
- The check also fails on a slot id or distribution the contract does not define, a slot value or route `load` that is not a function, a route without a string `path`, a route path the route registry's `patternProblem` rejects (for example `:id?`, or no leading `/`), and a `plugins/` folder with no `manifest.ts`. tsc never sees an overlaid manifest, so these run-time checks stand in for `satisfies PluginManifest`. A manifest that fails to resolve an import is told it may only `import type`.
- v0's optional-plugin stub skips `src/v1`, so a missing module in v1 fails the build.

## Scripts

| Script | Checks |
| --- | --- |
| `bun run typecheck:v1` | TypeScript-only files, styles only in `styles/`, allowed file types only, no symlinks, folder taxonomy; then `tsc` with `src/v1/tsconfig.json` |
| `bun run lint:v1` | Biome on `src/v1/` (warnings fail), then imports in code and in `styles/` CSS (nothing outside v1, folder contract, and v0 reaching v1 only through `@v1`), PropTypes and `ant-` checks, the single notification entry point, backend URLs, the HTTP client and raw requests only in `services/` and `plugins/<plugin>/services/`, then the styling policy (S1 to S8 above), then the icon rules |
| `bun run tokens:v1` | Regenerates `styles/tokens.css` from `styles/tokens.json` (via `styles/tokens.ts`; runs under bun, which imports the TypeScript source directly) |
| `bun run test:v1` | v1 unit tests (`vitest.v1.config.mts`, then cloud plugins with `vitest.v1-plugins.config.mts`) with v1's own coverage threshold, then the guardrail fixtures in `test-fixtures/v1-boundary/`, `test-fixtures/v1-harness/` and `test-fixtures/v1-unit-gate/` (the coverage threshold fails a run, and CI runs the rig group's config). The harness is documented in `test/README.md` |
| `bun run seam:v1` | Seam guard: v1 work changes v0 (`src/` outside v1, `public/`) only at the files in `scripts/v1-seam-allowlist.json`, compared with `origin/main` |
| `bun run separation:v1` | No enterprise plugin code: no folder under `plugins/` is tracked in the public repository |
| `bun run bundle:v1` | Production build, then no v1 module reaches a v0 module or antd through the imports Rollup resolved |

In CI these run as separate `v1 · …` checks (`.github/workflows/ci-frontend-v1.yaml`
and `ci-frontend-v1-seam.yaml`), apart from v0's checks. `lint:v1` and CI
fail on any Biome warning under `src/v1/`, and the accessibility rules are
errors there. A PR that is v1 work and needs a v0 change outside the seam
carries the `v0-change` label, which turns the seam check into a report.

Biome (`biome.json`) also reports the banned imports and the plain spellings of
the v0 ↔ v1 boundary, so `biome ci` and editors flag them too: `@/`, `../`,
`/src/` and `src/` in v1; `@v1/...`, `@/v1`, `src/v1`, `/src/v1` and relative
`./v1` / `../**/v1` in v0. The relative v0 patterns match any folder named
`v1`, so no v0 folder may take that name. Everything else (the folder
contract, templates, globs, `new URL`, CSS, symlinks) is checked only by
`scripts/check-v1.mjs`, the styling policy by `scripts/check-v1-styles.mjs`,
the icon rules by `scripts/check-v1-icons.mjs`, and types by `src/v1/tsconfig.json`.
