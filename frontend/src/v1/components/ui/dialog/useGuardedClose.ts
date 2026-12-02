import {
  type RefObject,
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

export type CloseGuard = Readonly<{
  /** While true, a request to close is ignored. */
  busy?: boolean;
  /** The dirty guard: asked when Escape, an outside click, Close or Cancel would close; false or a throw keeps the dialog open. */
  beforeClose?: () => boolean | Promise<boolean>;
  onOpenChange: (open: boolean) => void;
}>;

type Guard = NonNullable<CloseGuard["beforeClose"]>;
type Answer = "yes" | "no" | "failed";

// A guard that throws or rejects keeps the dialog open; the error is logged.
async function answerOf(guard: Guard): Promise<Answer> {
  try {
    return (await guard()) ? "yes" : "no";
  } catch (error) {
    console.error(
      "[v1 dialog] beforeClose failed; the dialog stays open",
      error,
    );
    return "failed";
  }
}

/** The pending ask's token, and whether the last ask threw; a close drops both. */
function useAskState(open: boolean) {
  const pending = useRef<object | null>(null);
  const [failed, setFailed] = useState(false);
  useLayoutEffect(() => {
    if (!open) {
      pending.current = null;
      setFailed(false);
    }
  }, [open]);
  return { pending, failed, setFailed };
}

/** A yes closes when it commits (never after unmount), unless the dialog is busy or closed by then. */
function useCloseOnYes(
  pending: RefObject<object | null>,
  busy: boolean,
  onOpenChange: (open: boolean) => void,
): (token: object) => void {
  const [yes, setYes] = useState<object | null>(null);
  // It commits with the guard's own updates, so a busy the guard set and cleared reads false.
  useLayoutEffect(() => {
    if (yes === null) {
      return;
    }
    setYes(null);
    if (yes === pending.current) {
      pending.current = null;
      if (!busy) {
        onOpenChange(false);
      }
    }
  }, [yes, busy, onOpenChange, pending]);
  return setYes;
}

/** Asks the guard under a new token; a no or a throw ends the ask at once. */
function ask(
  pending: RefObject<object | null>,
  guard: Guard,
  onYes: (token: object) => void,
  setFailed: (failed: boolean) => void,
): void {
  const token = {};
  pending.current = token;
  setFailed(false);
  void answerOf(guard).then((answer) => {
    if (pending.current !== token) {
      return;
    }
    if (answer === "yes") {
      onYes(token);
      return;
    }
    pending.current = null;
    setFailed(answer === "failed");
  });
}

/**
 * Wraps `onOpenChange` so a close the user asks for first passes `busy` and
 * `beforeClose`; a request while the guard is asking is ignored. `failed` is
 * true after the guard threw, until the next request or close.
 */
export function useGuardedClose({
  open,
  busy = false,
  beforeClose,
  onOpenChange,
}: CloseGuard & Readonly<{ open: boolean }>) {
  const { pending, failed, setFailed } = useAskState(open);
  const closeOnYes = useCloseOnYes(pending, busy, onOpenChange);
  const request = useCallback(
    (next: boolean) => {
      if (next) {
        onOpenChange(true);
      } else if (busy || pending.current) {
        return;
      } else if (beforeClose) {
        ask(pending, beforeClose, closeOnYes, setFailed);
      } else {
        onOpenChange(false);
      }
    },
    [beforeClose, busy, closeOnYes, onOpenChange, pending, setFailed],
  );
  return { request, failed };
}
