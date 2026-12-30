# Frontend v1

The v1 frontend, built alongside v0 (everything else under `src/`) until v0 is
retired.

## Rules

`bun run typecheck:v1` and `bun run lint:v1` enforce the v1 rules (file
types, imports, styling, icons, core components); each message names the
fix. A new rule goes into `scripts/check-v1*.mjs` with a failing and a passing
case in `test-fixtures/v1-boundary/`, not into this file.

What tooling cannot check:

- Themes (`light`, `dark`, `unstract`, `system`) are set as `data-theme` by
  `ThemeProvider`; colours come from the tokens in `styles/tokens.json`.
- Shared glyphs come from `lib/icons.ts`; logos and flags from
  `components/ui/BrandMark`.

## Components

Use these; do not build another. Each folder README has the props, keyboard
and rules.

- `components/ui/button`: buttons, icon buttons, links, key chips, groups.
- `components/ui/chart`: line, area, bar, stacked bar, sparkline.
- `components/ui/code`: code, JSON, diffs, Markdown, copy, code editor.
- `components/ui/data-table`: the one table for every list.
- `components/ui/dialog`: the dialog shell and `confirm()`.
- `components/ui/display`: cards, badges, status chips, run history, avatars,
  stat tiles, key-value lists, separators, scroll areas.
- `components/ui/feedback`: toasts (`notify()`), alerts, skeletons, progress.
- `components/ui/form`: text inputs and `Field`.
- `components/ui/list-toolbar`: search, filters and sort above a list.
- `components/ui/menu`: dropdown and context menus, command palette.
- `components/ui/navigation`: accordion, breadcrumb, pagination, stepper.
- `components/ui/overlay`: drawer, popover, hover card, tooltip.
- `components/ui/select`: select, combobox, multi-select, segmented control.
- `components/ui/toggles`: checkbox, switch, radio group, slider.

`navigation` has no README yet; read its `index.ts`.

## Data layer

- Server state goes through TanStack Query and the typed functions in
  `services/` (see `services/README.md`).
- Render a read with `QueryView`; a screen's loading, empty and error states
  come from `components/patterns/screen-states/` (see its README). Map a
  failed save onto fields with `applyServerErrors()` or `mapFieldErrors()`.
- Share a resource through `ShareAccessDialog` in
  `components/patterns/share-access/` (see its README), with its
  `ShareAdapter` from `services/sharing.ts`. Do not build another share or
  co-owner dialog.

## Version switch and route registry

`VersionSwitch` renders v1 for a URL whose page is live in `app/registry/`.

- **Declare** a page in `app/registry/entries.ts` (`PAGES`) with its routes,
  the v0 mapping and its `access`, and add it to `app/pages.ts`. It stays v0.
  Keys are `UN01`–`UN20`, `LW01`–`LW07`, `AH01`–`AH07`, `PORT-<NAME>` (a v0 page ported
  without a redesign) or `DEMO-<NAME>`.
- **Register** it at go-live by adding its key to `REGISTERED_PAGES`.
  `app/registry/validate.test.ts` checks every entry. `llm-whisperer` and
  `verticals` are reserved first segments, so `/:orgName/...` never matches
  them.
- `VITE_V1_DEV_ROUTES=true` adds demo pages and the
  `localStorage["unstract.v1.preview"]` page preview.
- `VITE_DISTRIBUTION` (`oss` default, `cloud`, `onprem`) drops entries and
  plugins that do not list it.

## Session and guards

- `V1App` loads the session once per page load; read it with `useSession()`
  from `@v1/lib/session`. v1 shares v0's cookies.
- A registry entry's `access` picks its guard: `guest`, `public`,
  `authenticated`, `admin` (not in OSS) or `platform-admin`.
- A `public` page renders for a guest and for a signed-in visitor, and reads
  the session with `useOptionalSession()`. On a URL with `:orgName` it is
  guarded as `authenticated`.
- On a signed-in route without `:orgName` (API Hub's, LLMWhisperer's
  checkout and marketplace), the organisation is re-checked on open and on
  window focus; if another tab switched it, the page offers a reload.
- Permissions come from `lib/permissions.ts`. Hide what the user may not do;
  never show it disabled.

## Shell

`shell/` is the app shell: top bar, rail, context bar, tab bar and `<main>`,
the only part that scrolls.

- `RouteGate` wraps a signed-in page in `AppShell` for the product
  `shellProduct(entry)` picks: LLMWhisperer when every `v1Routes` pattern
  starts with `/llm-whisperer/:orgName`, API Hub when every one starts with
  `/verticals`, Document Studio when every one starts with `/:orgName`,
  otherwise no shell; a `public` page never gets
  one. Gates render outside the
  shell; the page's error boundary and loading state render inside it.
- Each product in `shell/destinations.ts` has its own rail and search
  source; a product with `search: null` shows no search. A `staffOnly`
  destination shows only when `user.isStaff` is true.
- A page names itself with `ContextBar` (`title`, `back`, `subtitle`,
  `actions`), which renders its `<h1>`, and adds a `TabBar` for tabs. Both
  portal into the shell's bars; the page renders the selected tab and drives
  a route tab from the URL (see `pages/demo/`).
- On a `ui:bg-sidebar` surface, use the `sidebar-*` tokens: page tokens fail
  contrast on the Unstract theme's navy bars. `TAB_ON_SIDEBAR_CLASS` and
  `SIDEBAR_ICON_BUTTON_CLASS` apply them.
- A page's outer element is a `<div>`, never `<main>`. Wrap content that
  needs a wide window in `UnsupportedWidth`.
- At go-live, a page adds `page: { key, pattern }` to its destination in
  `shell/destinations.ts`; the rail links to v0 until the page is live. A v1
  pattern outside the destination's `v0Path` goes in `activeOn`.
- `AppShell` takes `search` and `notifications` as nodes; the caller owns
  the control and its state.

## Folders and what each may import

Every folder may import from itself. Test files may also import `test/`.

| Folder                 | Holds                                                    | May import from                                                                                                                |
| ---------------------- | -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `index.ts`             | Public entry: the version switch and its helpers         | everything                                                                                                                     |
| `app/`                 | Entry, providers, router, route registry                 | everything                                                                                                                     |
| `components/ui/`       | Core components                                          | `lib/`, `styles/`, `assets/`                                                                                                   |
| `components/patterns/` | Composites built from core components                    | `components/ui/`, `lib/`, `services/`, `stores/`, `hooks/`, `assets/`                                                          |
| `shell/`               | Top bar, rail, context bar, tab bar                      | `components/ui/`, `components/patterns/`, `services/`, `stores/`, `hooks/`, `lib/`, `assets/`                                  |
| `pages/<page>/`        | One folder per page                                      | `components/ui/`, `components/patterns/`, `shell/`, `services/`, `stores/`, `hooks/`, `lib/`, `styles/`, `assets/`, `plugins/` |
| `services/`            | Typed service modules and the HTTP client                | `lib/`                                                                                                                         |
| `stores/`              | Zustand stores                                           | `lib/`                                                                                                                         |
| `hooks/`               | Shared hooks                                             | `lib/`                                                                                                                         |
| `lib/`                 | Pure helpers                                             | —                                                                                                                              |
| `styles/`              | Tokens and global v1 styles                              | `lib/`, `assets/`                                                                                                              |
| `assets/`              | Static files                                             | —                                                                                                                              |
| `plugins/`             | The plugin loader; the cloud overlay adds plugin folders | everything                                                                                                                     |
| `test/`                | Render helpers, fixtures, network mocks                  | everything                                                                                                                     |

## Plugins

- `lib/plugins/types.ts` names every slot. Pages and the shell render
  `<Slot id props fallback />`; an empty or failed slot shows its fallback,
  unless `failed` is given. A route gate must pass `loading` and `failed`,
  so it never fails open.
- A plugin is `plugins/<id>/manifest.ts` (`satisfies PluginManifest`, only
  `import type`). `scripts/v1-plugins.mjs` rejects clashes on every build.
- A manifest's `rail` lists the rail destinations it provides (ids from
  `RAIL_DESTINATIONS` in `lib/rail.ts`); the shell shows a plugin-only
  destination (Agentic Studio, Human Review, every LLMWhisperer and API Hub
  item) only
  when a plugin declares it.
- A page slot holds a whole cloud-only page: OSS declares the page and a host
  that renders only the slot (`page.lw-account`, `page.lw-marketplace` and
  `page.lw-checkout` in `pages/lw-*/`; `page.hub-home` and
  `page.hub-subscriptions` in `pages/hub/`).
- The sign-in page (`pages/landing/`) offers Document Studio and Log in only.
  `landing.offer` changes the products, the URLs and whether there is a
  sign-up, `landing.sign-up` adds to the sign-up screen, and `landing.home`
  takes a signed-in visitor to their product. Their props are in
  `lib/landing.ts`.
- No plugin route is mounted yet; the first one teaches `VersionSwitch` to
  match it.

## Scripts

| Script                  | Checks                                                                   |
| ----------------------- | ------------------------------------------------------------------------ |
| `bun run typecheck:v1`  | File types, folder taxonomy, then `tsc`                                  |
| `bun run lint:v1`       | Biome (warnings fail), imports, styling, icons                           |
| `bun run tokens:v1`     | Regenerates `styles/tokens.css`                                          |
| `bun run test:v1`       | Unit tests with coverage, then guardrail fixtures (see `test/README.md`) |
| `bun run seam:v1`       | v0 changes only in `scripts/v1-seam-allowlist.json` files                |
| `bun run separation:v1` | No plugin folder tracked in the public repository                        |
| `bun run bundle:v1`     | Production build; no v1 module reaches v0 or antd                        |

CI runs these as separate `v1 · …` checks. A v1 PR that must change v0
outside the seam carries the `v0-change` label.
