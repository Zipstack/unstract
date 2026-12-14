# Dialogs

One dialog shell and one way to confirm (P1-T07, UN-4316). Import from
`@v1/components/ui/dialog`. The header, footer, Escape and outside-click rules
and focus return come from `@v1/components/ui/overlay` (P1-T08, UN-4315).

## Dialog

- Parts: `Dialog`, `DialogTrigger`, `DialogContent`, `DialogHeader`,
  `DialogBody`, `DialogFooter`, `DialogCancel`.
- `size` on `DialogContent`: `sm` 512 (confirms), `md` 576 (default, forms),
  `lg` 896, `full` (full height, up to 1280). The body scrolls, and is a tab
  stop (named "Content", or pass `aria-label`) so the keyboard can scroll it;
  the header and footer stay.
- `open`, `defaultOpen` and `onOpenChange` work as in Radix.
- `busy`: Escape, outside click, Close and Cancel do nothing; Close and Cancel
  are off but keep focus. Give the primary button `loading`.
- `dismissible` (default true): false keeps the dialog open on an outside
  click; Escape still closes it.
- `beforeClose`: asked when Escape, an outside click, Close or Cancel would
  close the dialog; false keeps it open, and so does a throw, which is logged
  and shows under the header. A parent that sets `open={false}` is not asked.
  A yes waits while the dialog is busy, and is dropped if the dialog has closed
  since. A guard that saves awaits it (`await save.mutateAsync(values)`, with
  `busy` from the mutation) and returns true only after: a yes that does not
  wait closes the dialog even when the save fails. For unsaved changes:
  `beforeClose={() => !dirty || confirm({ ... })}`.
- Focus is trapped. It starts on the control marked `data-autofocus`, else the
  body's first control, else Close, skipping any that is hidden or disabled. On
  close it returns to the opener, or to its menu's trigger when a menu item
  opened it.
- `DialogHeader` takes `title`, `description`, `leading` (an icon), `badge`
  and `titleSize`: `page` 20 (default, forms) or `section` 16 (confirms, as
  drawn).
- The dialog is named by the header's title and described by its description.
  Without a description, pass `aria-describedby={undefined}` to
  `DialogContent`.
- A form wraps the body and footer: `<form className="ui:contents">`.
- Footer buttons are `lg` (36), as drawn; `DialogCancel` defaults to it.
- A filled `SearchField` clears on Escape before the dialog closes.
- A dialog a popover opens is rendered beside it, not inside `PopoverContent`
  (see Popover in `components/ui/overlay/README.md`).
- The page behind is not scroll-locked, as with a drawer: Radix's
  `Dialog.Overlay`, left out, also stops the wheel in a popover or search menu
  opened from the dialog.

## confirm()

- `await confirm(options)` resolves true or false. `ConfirmHost` mounts
  beside each v1 page, inside its gate, so `details` may use the page's
  session, route and plugins. With no host by the next task, `confirm()`
  resolves false and warns. A confirm is a `role="alertdialog"`.
- `title` is the question and names the dialog. `tone`:
  - `standard` (default): `description`, `confirmLabel`.
  - `destructive`: also `consequence` (the red note). The button is the solid
    destructive one, focus starts on Cancel, and an outside click does not
    close it.
  - `blocked`: `reason` instead of a description, only Close (`closeLabel`
    renames it), and an optional `link` ("Open project") that closes it.
    Always resolves false.
- Optional: `details` (a panel under the text), `icon` (the header chip;
  destructive defaults to the warning glyph), `confirmIcon`, `cancelLabel`.
- `details` may suspend (a lazy part): the dialog shows at once, and the confirm
  button waits, `loading`, until it has loaded. If it cannot load, an alert
  takes its place and the button stays off. The text is read out when the
  dialog opens, so pass it ready; if it suspends, the same holds.
- A `QueryView` or a plugin `Slot` never suspends the dialog, so the button
  does not wait for it: load what the user must see before you ask.
- `action`: the dialog stays open and busy until it settles; true then means
  it already ran, so do not run it again. A throw keeps the dialog open, is
  logged and shows under the header as an `InlineAlert`, worded by
  `ConfirmHost`'s `describeError` (v1's host shows the API error's message and
  request id, and nothing for a cancel or an expired session). Pass
  `meta: { notify: false }` to a mutation the action runs: the dialog shows
  the failure, and a modal hides toasts from keyboard and screen-reader users.
- While the dialog on screen runs its `action`, every `confirm()` resolves
  false and logs, wherever it is called from. Never call it from an `action`.
- Leaving the page, or moving to another path on it (`ConfirmHost`'s `scope`),
  closes the open confirms and answers them false. One asked in the same tick
  as a move belongs to where the move goes; a page still loading its code has
  no host yet, so it resolves false and warns. A page that suspends in place
  has not left: its confirms stay open. One whose `action` runs still
  answers when the action settles, so its caller may be off screen by then:
  true, or false with the error as a toast that names the confirm (only logged
  once no v1 page is on screen).
- One confirm at a time; the next waits and takes focus when it shows. An
  answer in the first 400 ms after a request shows (the second click of a
  double click) is ignored, and so is a confirm that soon after its late content
  shows; a held Enter or Escape answers only once.

## Tests

`Dialog.test.tsx` and `ConfirmHost.test.tsx` cover behaviour and keyboard
use; `confirm.test.ts` and `useGuardedClose.test.ts` the queue and the close
guard. A page's test answers a confirm 400 ms after it shows: fake `Date`, as
`ConfirmHost.test.tsx` does, or in Playwright retry the click
(`expect(...).toPass()`). `markup.test.tsx` snapshots every gallery entry into
`__snapshots__/markup.md` and runs the accessibility scan on each. The entries
are in `dialog.gallery.tsx`, ready for P1-T01.
