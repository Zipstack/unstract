# File inputs

The one way v1 takes files and shows their upload. Import
everything from `@v1/components/ui/file-input`.

| Component | Use it for |
| --- | --- |
| `Dropzone` | Where files arrive: drop them, or open the picker by click, Enter or Space |
| `MultiFileQueue` | The files of one batch, one row each, with Retry and Remove |
| `FileRow` | One file that is not uploading: type icon, name, size, status |
| `UploadProgressRow` | One file on its way up: name, progress bar, percentage, Cancel |
| `FileTypeIcon` | The 32px type tile both rows start with |

The components hold no network code and no queue state. The consumer uploads,
keeps the list of `FileQueueItem`s and changes one item at a time.

```tsx
const [items, setItems] = useState<readonly FileQueueItem[]>([]);

<Dropzone
  accept=".pdf"
  maxSize={200 * 1024 * 1024}
  description="Supports PDF · up to 200 MB"
  onFiles={(accepted, rejected) => {
    setItems((current) => [
      ...current,
      ...accepted.map((file) => ({ id: newId(), name: file.name, size: file.size, type: file.type, status: "queued" as const })),
      ...rejected.map(({ file, reason }) => ({ id: newId(), name: file.name, size: file.size, status: "rejected" as const, error: reason })),
    ]);
  }}
/>
<MultiFileQueue
  aria-label="Uploads"
  items={items}
  onRetry={(id) => setItems((current) => current.map((item) => (item.id === id ? { ...item, status: "queued", progress: undefined, error: undefined } : item)))}
  onRemove={(id) => setItems((current) => current.filter((item) => item.id !== id))}
/>
```

## Dropzone

- `onFiles(accepted, rejected)` (required) runs once per pick or drop. Each
  `RejectedFile` has `file`, `code` (`type`, `size`, `count` or `folder`) and
  `reason`, a sentence ready to show. Each reason names the file ("scan.pdf is
  larger than 200 MB.") except the `count` one ("Only one file can be
  added."). A dropped folder is rejected with `folder`. Show rejections as `rejected` rows; reword them from
  `code` if the page needs to.
- `accept` takes the picker's syntax (`.pdf`, `image/*`, `application/json`,
  comma-separated) and is checked again on drop, where the browser does not
  apply it. A MIME type also matches by extension for common types, as the
  browser may report another type or none; for other types list the extension
  too. `maxSize` is in bytes. `multiple` defaults to true; when false
  only the first accepted file is kept and the rest are rejected with
  `count`. Limits are the consumer's: OSS Prompt Studio takes PDF up to
  200 MB. The backend validates again, so these only save a round trip.
- `label` is the prompt and the zone's accessible name ("Drag & drop files
  here, or browse"); `description` is the line under it and its accessible
  description.
- `disabledReason` refuses picks and drops and shows the reason in place of
  the description. The zone keeps focus and its drop handler
  (`aria-disabled`, not `disabled`), so a refused drop never opens the file
  in the tab.
- `ref` gets `{ open() }`, for a toolbar Upload button that opens the same
  picker; it does nothing while disabled.
- `data-testid` lands on the zone; the hidden input gets `<id>-input` (use it
  with Playwright's `setInputFiles`).
- The input is cleared after each pick, so the same file can be picked again.

## MultiFileQueue

- `items` are `FileQueueItem`s: `id`, `name`, `size` (bytes), optional
  `type` (MIME), `status` (`queued`, `uploading`, `done`, `failed`,
  `rejected`), `progress` (0 to 100, or null while unknown) and `error`.
- `onRetry(id)` shows Retry on failed rows and is called with that row's id
  only. Changing only that item is what lets a failed file retry alone while
  the rest of the queue runs on; the test in `MultiFileQueue.test.tsx` pins it.
- `onRemove(id)` shows Remove on every row and Cancel on uploading rows.
- When a row leaves or changes status, by a button or by itself, and focus
  went to the page with its button, focus moves to that row's first remaining button, else the first button in a
  later row, else in the nearest earlier row, else the list. It waits while
  the button stays, so a consumer may ask with `confirm()` first. Remove the
  row after `confirm()` resolves, not inside its `action`: the dialog still
  holds focus then, and the queue does not take it back. Focus the
  consumer or the user moved elsewhere stays, and a pointer press or focus
  outside the list (not in a dialog) cancels the move. The consumer does not
  manage focus.
- Holding Enter acts once: key repeats are ignored in the list.
- Name it with `aria-label` or `aria-labelledby`; the types require one.
- A polite live region announces a summary on every change ("4 files: 1
  uploaded, 1 uploading, 2 failed"). Rows do not announce on their own.
- `data-testid` lands on the list; each row's `<li>` gets
  `<id>-item-<item id>`.

## FileRow and UploadProgressRow

- `FileRow`: `name`, `size`, optional `type`, `status` (every status but
  `uploading`), `error` (shown under the size on failed and rejected rows),
  `onRetry` (failed rows only) and `onRemove`. The status is a `StatusChip`:
  Queued, Uploaded, Failed, Not accepted.
- `UploadProgressRow`: `name`, `size`, optional `type`, `progress` and
  `onCancel`. The bar is named "Uploading <name>"; with no progress it is
  indeterminate and the percentage is left out.
- Icon buttons are named after the file ("Retry contract.pdf", "Remove
  contract.pdf", "Cancel contract.pdf").

## Helpers

`partitionFiles(files, limits)` is the Dropzone's check, for files that
arrive another way (paste); it cannot tell a folder. `matchesAccept`, `formatFileSize` ("412 KB",
"3.4 MB"), `fileKind` and `queueSummary` are exported too.

## Tests

`Dropzone.test.tsx` covers the keyboard (Tab, Enter, Space), the picker,
dragover and drops, rejections and the disabled zone. `MultiFileQueue.test.tsx`
covers rows, retry isolation, remove and cancel, where focus lands after each,
and the live summary. `UploadProgressRow.test.tsx` covers the percentage.
`files.test.ts` covers the helpers. `markup.test.tsx` snapshots every gallery entry into
`__snapshots__/markup.md` and runs the accessibility scan on each in Light,
Dark and Unstract. The entries are in `file-input.gallery.tsx`. The drag-over
highlight has no prop, so the gallery cannot show it; the Dropzone test
checks it.
