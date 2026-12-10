# Data display

Small read-only pieces that show a fact, a state or a person. Import
everything from `@v1/components/ui/display`:

```tsx
import {
  Avatar,
  AvatarGroup,
  Badge,
  Card,
  Chip,
  KeyValueList,
  RunHistoryBar,
  runStatusName,
  runStatusTone,
  ScrollArea,
  Separator,
  StatTile,
  StatusChip,
} from "@v1/components/ui/display";
```

| Component | Use it for | Size |
| --- | --- | --- |
| `Badge` | A fixed fact or a count ("PDF", "12"); no state | 20 tall |
| `StatusChip` | A state: a dot plus a label | 20 tall |
| `Chip` | A selected value with an optional remove button (MultiSelect uses it) | 20 tall |
| `RunHistoryBar` | The last five runs as status pills | 26 tall |
| `Avatar` | A person or organisation, as a picture or initials | 24, 28, 32 or 36 (`xs` to `lg`) |
| `AvatarGroup` | Several avatars, overlapped, with a "+N" overflow | as `Avatar` |
| `Card` | A surface with a header, sections and a footer | |
| `StatTile` | A label, a value, a delta with direction and a caption | |
| `KeyValueList` | Label and value pairs | |
| `Separator` | A rule between content | |
| `ScrollArea` | A scrolling region | |

The layout components' props are in their source; `layout.gallery.tsx`
shows every variant.

`Chip` is also exported from `@v1/components/ui/select`.

## Rules

- **Status never relies on colour alone.** `StatusChip` always has a label;
  its dot is `aria-hidden`. `RunHistoryBar` pills show the status name.
- **One status vocabulary.** `STATUS_TONES` is `done` (green), `waiting`
  (amber), `failed` (red) and `not-started` (neutral). The dot, border and
  tint carry the `success`, `warning` and `destructive` colour (`input` for
  `not-started`); the text is `foreground` in every tone, because tone text
  on its own tint falls under 4.5:1 in some theme. It is
  separate from the navigation `STEP_STATES`, which track a user's progress
  through steps.
- **Badge or StatusChip.** A badge says what something is or how many; a
  status chip says how it is doing. A badge never gets a dot.

## Props

### `Badge`

| Prop | Type | Default |
| --- | --- | --- |
| `variant` | `"neutral" \| "count" \| "outline"` | `"neutral"` |
| `children` | `ReactNode` | required |
| `className` | `string` | |

### `StatusChip`

| Prop | Type | Default |
| --- | --- | --- |
| `tone` | `StatusTone` | required |
| `children` | `ReactNode`, the status in words | required |
| `className` | `string` | |

### `RunHistoryBar`

| Prop | Type | Default |
| --- | --- | --- |
| `runs` | `ReadonlyArray<{ id; status; label?; at? }>`, oldest first | required |
| `onSelect` | `(run) => void` | |
| `aria-label` | `string`, names the list | `"Recent runs"` |
| `className` | `string` | |

Only the last five runs show (`RUN_HISTORY_MAX`), oldest on the left; fewer
show as they are, and none shows "No runs yet". Each pill's text is the
status name (or `label`), shown uppercase, and screen readers also hear the
time: "Done, run at 28 Nov 09:12". `at` is shown as given, so format it
first. With `onSelect` each pill is a button; without it, plain text.

`runStatusName(status)` and `runStatusTone(status)` map a backend status,
ignoring case. The first six are a workflow execution's statuses, as the
last-run list sends them; the rest are a pipeline's `last_run_status`.

| Status | Name | Tone |
| --- | --- | --- |
| `COMPLETED` | Done | done |
| `ERROR` | Failed | failed |
| `PARTIAL_SUCCESS` | Partial | waiting |
| `EXECUTING` | Running | waiting |
| `PENDING` | Queued | waiting |
| `STOPPED` | Stopped | not-started |
| `SUCCESS` | Done | done |
| `FAILURE` | Failed | failed |
| `INPROGRESS` | Running | waiting |
| `RESTARTING` | Restarting | waiting |
| `YET_TO_START` | Not started | not-started |
| `PAUSED` | Paused | not-started |
| empty | Unknown | not-started |
| anything else | sentence-cased, `_` as spaces | not-started |

### `Avatar`

| Prop | Type | Default |
| --- | --- | --- |
| `name` | `string`, the accessible name and the initials | required |
| `src` | `string`; initials show until it loads, or if it fails | |
| `size` | `"xs" \| "sm" \| "md" \| "lg"` (24, 28, 32, 36) | `"md"` |
| `shape` | `"round" \| "square"`; a `className` radius overrides it | `"round"` |
| `tone` | `"neutral" \| "primary" \| "primary-muted"` | `"neutral"` |
| `initials` | `string`, shown instead of the derived letters | first letters of two words |
| `decorative` | `boolean`; hidden from screen readers | `false` |
| `className` | `string` | |

The avatar is one `role="img"` named `name`; the initials are hidden from
screen readers, so the name is heard once. The initials come from
`initials()` in `@v1/lib/organizations`; pass `initial(name)` for one letter
or `organizationInitials(name)` for an organisation. Make it `decorative`
when the name is already written or announced beside it (a labelled
trigger, a menu header).

### `AvatarGroup`

| Prop | Type | Default |
| --- | --- | --- |
| `people` | `ReadonlyArray<{ id; name; src? }>` | required |
| `max` | `number`, avatars shown before "+N" | `4` |
| `size` | as `Avatar` | `"md"` |
| `shape` | `"round" \| "square"` | `"round"` |
| `aria-label` | `string` | `"{n} people"`, or `"1 person"` |
| `className` | `string` | |

The "+N" is an image named "N more".

## Tests

`display.gallery.tsx` lists every variant and state. `markup.test.tsx`
snapshots their markup into `__snapshots__/markup.md` and runs axe on each
in Light, Dark and Unstract. `layout.gallery.tsx` and `layout.markup.test.tsx`
do the same for the layout components, with one axe pass. Each component also
has behaviour tests beside it.
