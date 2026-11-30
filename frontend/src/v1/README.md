# Frontend v1

The v1 frontend, built alongside v0 (everything else under `src/`) until v0 is
retired. Tooling enforces the rules below unless marked as convention.

## Rules

- **TypeScript only**, `strict`, no explicit `any`, no unused locals or
  parameters. Besides code, v1 holds only styles (in `styles/`), Vite asset
  types, JSON and Markdown.
- **Nothing outside `src/v1`**: no v0 component, store, hook, helper, CSS or
  shim, and no symlinks. Import with `./` inside a folder and `@v1/...`
  across folders; never `../`, `/src/...` or `src/...`. v0 imports only
  `@v1` (`src/v1/index.ts`).
- **Imports are string literals**, or a template whose fixed prefix names the
  folder (`` `@v1/pages/${name}/index.tsx` ``).
- **No PropTypes, no component style files, no antd.** Global styles live in
  `styles/` and static assets in `assets/`, imported via `@v1/...`.
- **Lucide is the only icon library**, by canonical name (`LoaderCircle`, not
  `Loader2`). Shared glyphs come from `lib/icons.ts`; logos and flags from
  `components/ui/BrandMark`.

## Styling

- Prefix every utility with `ui:` first (`hover:ui:flex` compiles to
  nothing). Merge classes with `cn` from `@v1/lib/cn`.
- Themes `light`, `dark`, `unstract` (or `system`) are set as `data-theme` by
  `ThemeProvider`. Colours come from tokens only.
- Portals use `getPortalContainer()`; focus is `ui:focus-visible:focus-ring`.
- `lint:v1` rejects inline styles, raw colours, pixel lengths, `!important`
  and selectors outside `.v1`. `style` may set only custom properties.
- Size icons with `ui:size-*`, not the `size` prop: v0's `svg.lucide` rule
  wins over the attribute.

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
- `components/ui/menu`: dropdown and context menus, command palette.
- `components/ui/navigation`: accordion, breadcrumb, pagination, stepper.
- `components/ui/overlay`: drawer, popover, hover card, tooltip.
- `components/ui/select`: select, combobox, multi-select, segmented control.
- `components/ui/toggles`: checkbox, switch, radio group, slider.

`navigation` has no README yet; read its `index.ts`.

## Data layer

- Server state goes through TanStack Query and the typed functions in
  `services/` (see `services/README.md`). Backend URLs and raw requests
  appear only there, in `plugins/<plugin>/services/` and in tests.
- Render a read with `QueryView`. Map a failed save onto fields with
  `applyServerErrors()` or `mapFieldErrors()`.

## Version switch and route registry

`VersionSwitch` renders v1 for a URL whose page is live in `app/registry/`.

- **Declare** a page in `app/registry/entries.ts` (`PAGES`) with its routes,
  the v0 mapping and its `access`, and add it to `app/pages.ts`. It stays v0.
- **Register** it at go-live by adding its key to `REGISTERED_PAGES`.
  `app/registry/validate.test.ts` checks every entry.
- `VITE_V1_DEV_ROUTES=true` adds demo pages and the
  `localStorage["unstract.v1.preview"]` page preview.
- `VITE_DISTRIBUTION` (`oss` default, `cloud`, `onprem`) drops entries and
  plugins that do not list it.

## Session and guards

- `V1App` loads the session once per page load; read it with `useSession()`
  from `@v1/lib/session`. v1 shares v0's cookies.
- A registry entry's `access` picks its guard: `guest`, `authenticated`,
  `admin` (not in OSS) or `platform-admin`.
- Permissions come from `lib/permissions.ts`. Hide what the user may not do;
  never show it disabled.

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
  `<Slot id props fallback />`; an empty or failed slot shows its fallback.
- A plugin is `plugins/<id>/manifest.ts` (`satisfies PluginManifest`, only
  `import type`). `scripts/v1-plugins.mjs` rejects clashes on every build.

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
