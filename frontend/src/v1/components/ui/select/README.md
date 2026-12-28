# Selection inputs

The one way v1 picks from a list: dropdowns, searchable pickers, chip inputs
and segmented switches (P1-T04, UN-4301). Import everything from
`@v1/components/ui/select`:

```tsx
import {
  Chip,
  Combobox,
  type LoadOptions,
  MultiSelect,
  SegmentedControl,
  Select,
  type SelectOption,
} from "@v1/components/ui/select";
```

| Component | Use it for | Size |
| --- | --- | --- |
| `Select` | One choice from a short, known list | 32 tall; under about 50 options |
| `Combobox` | One choice from a long or server-loaded list, by typing | 32 tall; any length, virtualised past 100 |
| `MultiSelect` | Several choices, shown as chips | 32 tall, grows as chips wrap; any length, virtualised past 100 |
| `SegmentedControl` | Exactly one of a few always-visible options | 32 tall; 2 to 5 options |
| `Chip` | A selected value with a remove button (MultiSelect uses it) | 20 tall |

## Rules

- **The trigger is the field frame.** `Select`, `Combobox` and
  `MultiSelect` build their frame from the form's `fieldFrameVariants`
  (`@v1/components/ui/form`, 32 tall, radius 8), so a select and a text
  input sit identically in a form and share hover, invalid, disabled and
  reduced-motion styling: `Select`'s trigger button takes
  `{ focus: "self" }`, and the `Combobox` and `MultiSelect` frames, which
  hold a text input, take `{ focus: "within" }` (the ring follows the
  input) with `fieldControlClass` on the input. `MultiSelect` swaps the
  fixed height for `min-h-8` and wraps its chips. Only `Select`'s trigger
  is `cursor-pointer`. None takes `readOnly`.
- **Where `ref` and `id` land.** On the focusable element, so focus-on-error
  and form-library registration reach it: `Select`'s trigger button, the
  `Combobox` and `MultiSelect` text input (not the frame), and
  `SegmentedControl`'s `radiogroup` (not an item). `ref` is React 19's
  plain prop; the components keep their own ref to the input alongside it.
  Inside `Field`, the Field's id replaces `id`. `refs.test.tsx` pins these.
- **Pick by list size.** `Select` (Radix Select) renders every option, so it
  is for lists under about 50 options. Longer lists, and anything loaded from
  the server, use `Combobox` (or `MultiSelect` for several values), which
  filter as you type and, past `VIRTUALIZE_ABOVE` = 100 options, render only
  the rows in view (`@tanstack/react-virtual`). `Select` never virtualises and
  has no `loading` prop. Past five always-visible options, a
  `SegmentedControl` becomes a `Select`.
- **One option model.** `Select`, `Combobox` and `MultiSelect` take
  `SelectOption` (`SegmentedControl` takes its own `SegmentedOption`, below):

  ```ts
  type SelectOption = Readonly<{
    value: string;
    label: string;
    description?: string;   // a second line, in the caption role
    leading?: ReactNode;    // a lucide icon or <ProviderLogo decorative … />
    disabled?: boolean;
    keywords?: readonly string[]; // extra words the filter matches
  }>;
  ```

  Values must be unique within a list: duplicate values are not supported,
  since the selection, the active option and each row's id are tracked by
  value.

  `keywords` feed the Combobox and MultiSelect filter (a case-insensitive
  substring of the label or any keyword, e.g. a model id). Type-ahead is
  Radix Select's own (it matches labels); `Combobox` and `MultiSelect`
  filter instead. Logos go in `leading`:
  `leading: <ProviderLogo provider={adapter.id} name={adapter.name} decorative />`
  from `@v1/components/ui/BrandMark` (decorative, because the label beside it
  already names it). A row is 32 tall, or 48 with a description, and
  `shrink-0`: Radix Select's viewport is a flex column capped in height,
  where a row would otherwise shrink to its text.
- **One list surface.** Every popover list is `LIST_SURFACE`: the popover
  colour, radius 10 (`rounded-lg`), `shadow-md` (board § 6, "dropdown
  menus"), at least 192 wide and the trigger's width, at most 320 tall. It is
  a flex column with hidden overflow and exactly **one** scroll element
  inside: Radix Select's Viewport, or the `Listbox` scroll element for the
  Popover lists. That scroll element is also capped at the height Radix
  finds free around the trigger (`--radix-select-content-available-height`
  or `--radix-popover-content-available-height`), so a short viewport scrolls
  the list instead of pushing the active option off-screen. In the Popover lists the status rows ("Loading…", "No
  options" or "No matches", "Could not load options") are `<output>`
  elements beside the `role="listbox"` element, never inside it, since a
  listbox may hold only options. `Select`'s list is Radix's listbox
  itself, so its "No options" row, shown only when the list is empty, is a
  disabled `role="option"` outside Radix's collection (the keyboard never
  lands on it): axe rejects a status element there, even inside a group,
  and an empty listbox.
- **Combobox pattern.** `Combobox` and `MultiSelect` follow the ARIA
  combobox-with-listbox pattern: focus stays on the input (`role="combobox"`,
  `aria-expanded`, `aria-controls`, `aria-autocomplete="list"`), which points
  at the active `role="option"` with `aria-activedescendant`, so moving
  through the list is announced without a live region. The list's status
  rows ("Loading…", the empty row, "Could not load options") are the only
  live regions: each is an `<output>` (role `status`, polite), so its text
  is announced when it appears.
  Each option's id is tied to its value, not its index, so when typing
  changes the first match the active id changes and a screen reader
  announces it. The listbox takes the field's `aria-labelledby` (or
  `aria-label`), and the chevron's `aria-controls` points at it. A virtual
  list gives each rendered row `aria-setsize` and `aria-posinset`.
  `MultiSelect`'s listbox is `aria-multiselectable`.

- **Forced colors.** Forced-colors mode (Windows High Contrast) drops
  backgrounds and shadows, so every state drawn only by a background also
  carries a transparent outline or border, which that mode paints in the
  system colour: the active or highlighted option row (a 1px outline inside
  its edge, `-outline-offset-1`; `outline-solid` because the row's
  `outline-none` clears the style), the `SegmentedControl` track (a 1px
  border with `p-px` inside it, the same 2px inset as before; a border
  because Radix's roving-focus root sets an inline `outline: none`, which
  also hid the old invalid outline) and its selected segment (a 1px border
  that replaces 1px of its 12px side padding), and the `Chip` (a 1px
  outline inside its edge). Under `border-box` sizing (from v0's preflight
  today) nothing moves in normal mode. Checked in Chromium with
  `forcedColors: "active"` against the real v0 and v1 stylesheets: every
  part above is painted, and in normal mode the chips, segments, tracks and
  option rows measure the same as before. `styles.test.tsx` pins the
  classes. The focus ring already carries a transparent outline
  (`focus-ring`); the field frames have real borders.

- **Hand-styled buttons.** The chevron ("Show options", 24 square), the
  `Combobox` Clear button and the `Chip` remove button (both 16 square) are
  plain `<button>`s styled here, not `IconButton`: `IconButton` comes in 32
  and 28 only. Swap them in if it gains a 24px size. The 16px Clear and
  remove buttons draw at 16 but take clicks over 24 × 24 (`HIT_AREA_24` in
  `lib/hitArea.ts`: an `after` box 4px past each edge, checked in Chromium);
  `styles.test.tsx` pins the classes.

### Keyboard

| Key | Select | Combobox | MultiSelect | SegmentedControl |
| --- | --- | --- | --- | --- |
| Typing | type-ahead on labels (Radix's own) | filters and opens | filters and opens | — |
| ArrowDown / ArrowUp | open, then move | open, then move (no wrap) | open, then move (no wrap) | — |
| ArrowLeft / ArrowRight | — | caret | caret | move focus, looping |
| Home / End | first / last option | first / last while open; caret while closed | as Combobox | first / last item |
| Enter | select and close | select and close; never submits the form while open | toggle; list stays open; never submits while open | select the focused item |
| Space | select | types a space | types a space | select the focused item |
| Escape | close, no change | close, restore the selected label | close, clear the query | — |
| Tab | — (Radix keeps focus in the open list) | close, restore the label | close, clear the query | leaves the group |
| Backspace | — | edits the text | edits the text; in an empty input removes the last chip | — |

Focus alone never opens a Combobox or MultiSelect; a click on the input
does (and in a MultiSelect a press on the frame's padding or a chip's label
focuses the input and opens it too). Home and End jump in the open list but
edit the caret while it is closed: the spec's "Home and End jump while a
list is open" over the APG's caret-only reading.

While an IME is composing (`isComposing` on the key event), `Combobox` and
`MultiSelect` leave its keys to it: the arrows, Home, End and Enter neither
move, open nor select, Escape cancels the composition without closing the
list, and Backspace edits the composition instead of removing a chip. Only
Tab still closes the list, since focus is leaving. `Select` and
`SegmentedControl` take no text, so no composition reaches them.

### Inside `Field`

`Select`, `Combobox`, `MultiSelect` and `SegmentedControl` read the
enclosing `Field` (`useFieldControl` from `@v1/components/ui/form`), as
`Input` does: the Field's id replaces the control's own `id`, its helper and
error ids come first in `aria-describedby` (then the control's own), and
`invalid` and `disabled` come from the Field unless the control's own props
say otherwise. `Field`'s `error` makes the control invalid.

```tsx
<Field label="Model" helperText="Used for every prompt" error={errors.model}>
  <Combobox options={models} value={model} onValueChange={setModel} />
</Field>
```

- **The name.** Inside `Field` the label names the control: `<label for>`
  for the `Select` trigger and the `Combobox` and `MultiSelect` input. A
  `<label for>` cannot name a `radiogroup`, so a `SegmentedControl` inside
  `Field` takes `aria-labelledby` pointing at the Field's label instead. The
  open `Combobox` and `MultiSelect` listbox is named by the same label.
  Outside `Field`, pass `aria-label` or `aria-labelledby`; the types do not
  demand one, since inside `Field` neither is needed. A caller's own
  `aria-label` or `aria-labelledby` wins over the Field's label.
- Outside `Field` nothing changes: each control uses its own `id`,
  `aria-describedby`, `invalid` and `disabled`.
- **Clicking the Field's label** (checked in Chromium): on a `Select` it
  opens the list, and Radix moves focus into it, onto an option; on a
  `Combobox` or `MultiSelect` it focuses the input and opens the list (the
  label's click reaches the input's click handler); on a `SegmentedControl`
  it does nothing: the label's `for` points at the group, which is not a
  labelable element, so nothing is focused and the selection is unchanged.
- **No read-only.** `Field`'s `readOnly` is not supported by these four
  controls: inside a read-only `Field` the control stays editable. Use
  `disabled` instead.

### SegmentedControl ruling

The design has no segmented-control frame. `SegmentedControl` takes the
shadcn tab-list treatment on the v1 tokens: a `muted` track with a 2px
inset, and the selected item as a `background` pill with `shadow-sm`.

## Select

```tsx
<Select aria-label="Mode" options={modes} value={mode} onValueChange={setMode}
  placeholder="Select a mode" />
```

| Prop | Type | Default | |
| --- | --- | --- | --- |
| `options` | `readonly SelectOption[]` | required | every one is rendered |
| `value` / `defaultValue` / `onValueChange` | `string` / `(value: string) => void` | — | controlled or not |
| `placeholder` | `string` | — | shown with no value |
| `name`, `required` | `string`, `boolean` | — | reach the hidden native select Radix renders inside a `<form>` |
| `disabled`, `invalid` | `boolean` | `false` | `invalid` sets `aria-invalid` and `data-invalid` |
| `id`, `aria-label`, `aria-labelledby`, `aria-describedby` | `string` | — | on the trigger |
| `className` | `string` | — | the trigger |
| `ref` | `Ref<HTMLButtonElement>` | — | the trigger button |

- A `value` or `defaultValue` that matches no option shows the placeholder:
  the wrapper maps it to `""`, since this Radix version would otherwise
  render a blank trigger.
- An option with `value: ""` makes Radix throw; `""` is Radix's "no value".
- No `loading` prop: a list you have to load belongs in a `Combobox`. An
  empty `options` shows a "No options" row.
- The trigger shows the selected option's `leading` and label, never its
  description.
- Disabling it while the list is open closes the list (the wrapper holds
  Radix's open state, since Radix's `disabled` reaches only the trigger),
  so no option can be chosen while disabled.

## Combobox

```tsx
<Combobox aria-label="Model" options={models} value={model} onValueChange={setModel} />
<Combobox aria-label="Connector" loadOptions={searchConnectors} value={id}
  selectedOption={savedConnector} onValueChange={(value, option) => …} />
```

| Prop | Type | Default | |
| --- | --- | --- | --- |
| `options` | `readonly SelectOption[]` | `[]` | filtered on the client |
| `loadOptions` | `LoadOptions` = `(query: string, signal: AbortSignal) => Promise<readonly SelectOption[]>` | — | server search; `options` are ignored |
| `value` / `defaultValue` | `string \| null` | `null` | controlled or not |
| `onValueChange` | `(value: string \| null, option: SelectOption \| null) => void` | — | `null` when cleared |
| `selectedOption` | `SelectOption \| null` | — | names a preset `value` before the first load |
| `placeholder`, `emptyText` | `string` | — | `emptyText` replaces "No options" / "No matches" |
| `name` | `string` | — | a hidden input with the value, only while enabled |
| `disabled`, `invalid` | `boolean` | `false` | |
| `id`, `aria-label`, `aria-labelledby`, `aria-describedby` | `string` | — | on the input |
| `className` | `string` | — | the frame |
| `ref` | `Ref<HTMLInputElement>` | — | the text input |

- While closed the input shows the selected label (and its `leading`),
  selected when the input takes focus or is clicked, so typing replaces it
  with the query. Enter or a click selects and closes; Escape, Tab and
  leaving the field close and restore the selected label.
- The chevron button ("Show options") toggles the list and keeps focus in
  the input; it is out of the tab order. The Clear button (shown with a
  value, while enabled) sets `null`.
- `loadOptions`: the first load after opening runs at once, later queries
  wait 250 ms. A query change drops the options at once, so the previous
  query's results are neither shown nor selectable while the next load
  waits. Each load aborts the one before through `signal`, a response for a
  query that is no longer current is dropped, and a "Loading…" row (with
  `aria-busy` on the listbox) or a "Could not load options" row shows the
  state. There is no retry button or error callback: typing a new query, or
  closing and reopening the list, loads again. "Loading…" shows from the moment the list opens, and closing drops
  the loaded options, so a reopened list never flashes stale options or "No
  options". Opening with a saved value before its options have loaded keeps
  that value active, so it is the active option once the results hold it
  (unless they return it disabled: a disabled option is never active). In async mode the client filters nothing: the loader's
  result is the list. Pass a stable or inline function, either works (it is
  read from a ref).
- The selected label comes from the current options, else from any option
  seen before (remembered by value, so it survives a filter or a server
  response that no longer holds it), else from `selectedOption`, else it is
  the value itself (a saved value no option names any more shows as its raw
  value, with the Clear button), as a `MultiSelect` chip does.
- Disabling it while the list is open closes the list, drops the typed text
  and shows the selected label again; it stays closed when enabled again.
  `useListbox` (shared with `MultiSelect`) also refuses to open or select
  while `disabled`, whatever calls it, and drops any query left behind.

## MultiSelect

```tsx
<MultiSelect aria-label="Tags" options={tags} value={selected} onValueChange={setSelected}
  placeholder="Add tags" />
```

| Prop | Type | Default | |
| --- | --- | --- | --- |
| `options`, `loadOptions`, `placeholder`, `emptyText` | as Combobox | | the placeholder shows only with no chips |
| `value` / `defaultValue` | `readonly string[]` | `[]` | chip order; duplicates in a controlled `value` collapse |
| `onValueChange` | `(values: readonly string[]) => void` | — | |
| `selectedOptions` | `readonly SelectOption[]` | — | names preset values before the first load; a chip's label comes from the current options, then any option seen, then these, then the raw value |
| `name` | `string` | — | one hidden input per value, only while enabled |
| `disabled`, `invalid`, `id`, `aria-label`, `aria-labelledby`, `aria-describedby`, `className` | as Combobox | | |
| `ref` | `Ref<HTMLInputElement>` | — | the text input |

- Enter or a click toggles an option and keeps the list open, with the
  query cleared and the toggled option still active; choosing a selected
  option again removes it.
- Chips (`Chip`, 20 tall, `muted`) each have a remove button named
  "Remove {label}". The remove buttons are out of the tab order (one tab stop
  for the field, not one per chip): from the keyboard, Backspace in an empty
  input removes the last chip, and the open list toggles any chosen option
  off with Enter.
- Disabling it while the list is open closes the list and clears the query,
  as in `Combobox`.

## SegmentedControl

```tsx
<SegmentedControl aria-label="Layout" value={layout} onValueChange={setLayout}
  options={[{ value: "split", label: "Split" }, { value: "unified", label: "Unified" }]} />
```

| Prop | Type | Default | |
| --- | --- | --- | --- |
| `options` | `readonly SegmentedOption[]` (`{ value, label, icon?, disabled? }`) | required | 2 to 5; any other count throws during render |
| `value` / `defaultValue` | `string` | the first enabled option | |
| `onValueChange` | `(value: string) => void` | — | only with a new, non-empty value |
| `disabled` | `boolean` | `false` | disables every item |
| `invalid` | `boolean` | `false` | `aria-invalid` and `data-invalid` on the group, drawn as a destructive 1px border on the track's edge |
| `id`, `aria-describedby` | `string` | — | on the group |
| `aria-label`, `aria-labelledby` | `string` | — | names the group |
| `className` | `string` | — | the group |
| `ref` | `Ref<HTMLDivElement>` | — | the `radiogroup` |

- Exactly one item is always selected; clicking the selected item keeps it.
- Radix ToggleGroup `type="single"` renders a `radiogroup` of `radio` items
  with `aria-checked`. Activation is manual: the arrows (Left/Right, looping,
  skipping disabled items) and Home/End move focus only, and Space or Enter
  selects. A native radio group selects as focus moves; this one does not.
- `label` is always shown and is the item's name; `icon` is a decorative
  lucide icon before it, sized 16.
- Caller contract: `value` must match an enabled option (a controlled
  `value` is shown as given, so one that matches none leaves every item
  unchecked). Uncontrolled, the selection always names an enabled option:
  a `defaultValue` that names no option, or a disabled one, falls back to
  the first enabled option, as no `defaultValue` does, and so does a
  selection whose option a later `options` removes or disables (worked out
  while rendering, so no frame shows nothing selected). The fallback is
  kept: if the old option comes back, the selection stays on the fallback
  until the user picks again. A fallback is not a choice, so it never calls
  `onValueChange`; a caller that needs to know what is selected should
  control `value`. With every option disabled nothing is selected. There
  is no `name` and no form input, so nothing else reads the selection.

## Chip

`<Chip label="Invoices" onRemove={…} />`

| Prop | Type | Default | |
| --- | --- | --- | --- |
| `label` | `string` | required | the text; the remove button is named "Remove {label}" |
| `onRemove` | `() => void` | — | adds the remove button |
| `removeFocusable` | `boolean` | `true` | `false` takes the remove button out of the tab order (as MultiSelect does) |
| `disabled` | `boolean` | `false` | disables the remove button |
| `className` | `string` | — | the chip |

## Gallery and tests

`select.gallery.tsx` lists every closed state (each entry is static:
controlled values, no handlers, an `aria-label` on every control). Until the
component gallery (P1-T01) lands, `markup.test.tsx` renders each entry,
snapshots its markup in `__snapshots__/markup.md` and runs axe on it. Open
lists are not gallery entries: Radix portals them out of the rendered
container. `Listbox.test.tsx` and the component tests cover them, including
axe on the open state.
`Field.test.tsx` covers each control inside `Field`, `refs.test.tsx` where
`ref` and `id` land, `styles.test.tsx` the classes happy-dom cannot render
(forced colors, row shrink, the field frame, hit areas) and
`shared.test.tsx` the popover-list plumbing.

- Radix Select is modal while open: it aria-hides the rest of the page,
  its own focus guards and the trigger included, so a page scan of an open
  `Select` turns `aria-hidden-focus` off (`Select.test.tsx`); every other
  rule runs.
- Virtual lists need a laid-out scroll element: call `stubLayout()` from
  `@v1/test` (the 1,000-option tests in `Combobox.test.tsx` and
  `Listbox.test.tsx` do).
- Radix Select needed no DOM stubs under happy-dom 20, which has
  `scrollIntoView`, `hasPointerCapture`, `PointerEvent` and `ResizeObserver`.
