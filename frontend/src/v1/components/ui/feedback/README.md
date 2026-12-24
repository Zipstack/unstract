# Feedback

Toasts, inline alerts, skeletons, spinners and progress. Import from
`@v1/components/ui/feedback`.

- One notification entry point: `notify()` or `toast.success/error/warning/info`
  from `@v1/lib/notify`, which `services/` can reach too. The `Toaster` here
  implements it; mount it once inside the v1 root. With no `Toaster` mounted,
  `notify()` only logs to the console (with the request id); nothing is shown
  or queued. `lint:v1` rejects sonner, react-hot-toast, react-toastify and
  notistack outside this folder, and outside it allows radix-ui only as a
  static named import that does not name `Toast` (Biome already rejects antd
  in v1).
- Errors are announced assertively, everything else politely. Toasts stack
  bottom-right (at most three), pause while hovered or focused, and F8 moves
  focus to them; pass `persistent` to keep one until it is dismissed. At the
  limit, timed toasts go before persistent ones; if all three are persistent
  the oldest goes. Reusing an `id` replaces a toast with a fresh one (new
  timer, announced again). A `requestId` is shown on the toast.
- Loading is a skeleton (`Skeleton` + `SkeletonText`, `SkeletonBlock`,
  `SkeletonAvatar`, `SkeletonTableRows`), never a spinner inside a card.
  `Spinner` sits only in buttons and running text. Screen errors use
  `ErrorState` or `QueryView` from the shared screen states. Reserve
  `InlineAlert` for documented exceptions, such as a failed dialog action.
