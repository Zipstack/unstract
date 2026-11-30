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
| `RunHistoryBar` | The last five runs as clickable status pills | 26 tall |
| `Avatar` | A person or organisation, as a picture or initials | 24 (`sm`) or 32 (`md`) |
| `AvatarGroup` | Several avatars, overlapped, with a "+N" overflow | as `Avatar` |
| `Card` | A surface with a header, sections and a footer | |
| `StatTile` | A label, a value, a delta with direction and a caption | |
| `KeyValueList` | Label and value pairs | |
| `Separator` | A rule between content | |
| `ScrollArea` | A scrolling region | |

The layout components' props are in their source; `layout.gallery.tsx`
shows every variant.

`Chip` is also exported from `@v1/components/ui/select`, where it started.

## Rules

- **Status never relies on colour alone.** `StatusChip` always has a label;
  its dot is `aria-hidden`. `RunHistoryBar` pills show the status name.
- **One status vocabulary.** `STATUS_TONES` is `done` (green), `waiting`
  (amber), `failed` (red) and `not-started` (neutral), from the `success`,
  `warning`, `destructive` and `muted-foreground` tokens over a tint. It is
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
show as they are, and none shows "No runs yet". Each pill is a button whose
text is the status name (or `label`), shown uppercase, and whose name adds
the time: "Done, run at 28 Nov 09:12". `at` is shown as given, so format it
first.

`runStatusName(status)` and `runStatusTone(status)` map a backend status,
ignoring case:

| Status | Name | Tone |
| --- | --- | --- |
| `SUCCESS` | Done | done |
| `ERROR` | Failed | failed |
| `PARTIAL` | Partial | waiting |
| `EXECUTING` | Running | waiting |
| `PENDING` | Queued | waiting |
| `STOPPED` | Stopped | not-started |
| anything else | sentence-cased | not-started |

### `Avatar`

| Prop | Type | Default |
| --- | --- | --- |
| `name` | `string`, the accessible name and the initials | required |
| `src` | `string`; initials show until it loads, or if it fails | |
| `size` | `"sm" \| "md"` | `"md"` |
| `shape` | `"round" \| "square"` | `"round"` |
| `className` | `string` | |

The avatar is one `role="img"` named `name`; the initials are hidden from
screen readers, so the name is heard once.

### `AvatarGroup`

| Prop | Type | Default |
| --- | --- | --- |
| `people` | `ReadonlyArray<{ id; name; src? }>` | required |
| `max` | `number`, avatars shown before "+N" | `4` |
| `size` | `"sm" \| "md"` | `"md"` |
| `shape` | `"round" \| "square"` | `"round"` |
| `aria-label` | `string` | `"{n} people"` |
| `className` | `string` | |

The "+N" is an image named "N more".

## Tests

`display.gallery.tsx` lists every variant and state. `markup.test.tsx`
snapshots their markup into `__snapshots__/markup.md` and runs axe on each
in Light, Dark and Unstract.
