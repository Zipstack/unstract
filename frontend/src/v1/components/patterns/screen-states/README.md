# Screen states

Every v1 screen composes its loading, empty, no-results, error and
no-permission states from this kit, and never draws its own. One pattern
across the product means a user learns it once, and the E2E five-state helper
can check every screen's loading, empty, error and no-permission states the
same way through `STATE_TEST_IDS`.

## Why the rules

- **Skeletons, not spinners.** A skeleton keeps the layout still when the data
  arrives; a spinner inside a card makes the page jump.
- **Two error forms.** When part of a screen fails, the rest is still useful,
  so `ErrorState` sits above that part and leaves it in place. When a page's
  first load fails there is nothing to keep, so `ErrorPanel` takes the page.
  `QueryView` draws `ErrorState`, because it renders inside a page that
  keeps its own header; `ErrorPanel` is for a screen that renders its own
  first-load failure.
  A failed refresh keeps the data on screen, because stale data is more
  useful than an error.
- **Route gates and `DataTable` keep their inline error.** A gate stands in
  for a page that has not drawn yet, and a table owns its own rows. A table's
  empty and no-results states still come from this kit: pass `EmptyState` or
  `NoResults` to `DataTable`, whose own default carries no state id. A table
  stays out of `QueryView`, which would swap it and its toolbar for a
  skeleton on every search or filter. On a 403 (other than the organisation
  switch below), a table page renders `NoPermission` in place of the table.
- **Lint holds screens to this.** Biome refuses `InlineAlert` and the
  skeletons in `pages/`, `shell/` and `plugins/`, from the `feedback` barrel
  (also spelled `feedback/` or `feedback/index`) and from its `InlineAlert`
  and `Skeleton` files. A namespace import (`import * as`) of the barrel
  slips past it. Some cases may still use
  them, each behind a `biome-ignore` that says why: a failed action (a
  dialog's submit), whose error stays by its buttons; an error the kit
  cannot draw, such as one with no Retry or a warning; and a skeleton shape
  the kit lacks, such as avatar rows.
  Biome replaces an earlier override's options rather than merging them, so
  the `pages/`, `shell/` and `plugins/` override in `biome.json` repeats
  every ban of the `src/v1/**` override; change both together. No test
  checks that the two lists match or that this override fires, so that
  note is the only guard.
- **A 403 has no Retry.** Retrying cannot grant access, so `NoPermission`
  offers no action. `QueryView` passes the backend's reason when it gives one,
  since some refusals are about ownership, which an admin cannot grant. The
  exception is the 403 the auth middleware sends when another tab switched
  organisation: a reload fixes that, so `QueryView` offers Reload instead.
- **Remove what the user may not use, do not disable it.** A disabled control
  invites a click that can never work.
- **Plain-language causes, plus the request id.** Users act on the cause;
  support needs the id.
- **Headings follow the page.** A panel state inside the shell sits under the
  context bar's `h1`, so it is an `h2`. `NoPermission` defaults to `h1` for
  the gate, which draws without the shell, so a caller inside the shell passes
  `heading="h2"`.
- **`UnsupportedWidth` lives in `@v1/shell`,** because `components/patterns/`
  may not import `shell/`.

## Where it departs from the design

- Title: the frame's 18/26 has no type token, so it uses `section-title`
  (16/24), as the other v1 panels do.
- Body: section 8 says 14/22, the drawn frame 14/20. It follows the frame
  (`body`).
- `ErrorState`'s fill is `muted`, as `InlineAlert`'s is: `destructive-muted`
  has no value yet.
- Skeleton bar radius and colour are not tokens yet.
