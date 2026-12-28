import { notify } from "@v1/lib/notify";
import { getPortalContainer } from "@v1/lib/portal";
import {
  type JSX,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { ConfirmDialog, type ConfirmError } from "./ConfirmDialog";
import {
  type ConfirmRequest,
  claimConfirms,
  currentConfirm,
  dropConfirms,
  openConfirms,
  setConfirmRunning,
  settleConfirm,
  subscribeConfirm,
} from "./confirm";

/** Answers this soon after a request shows are ignored: the second click of a double click. */
export const ANSWER_GUARD_MS = 400;

/** The request to show. One asked with a change of scope belongs to the new scope; the old one's are dropped. */
function useRequest(scope: string): ConfirmRequest | null {
  const owner = `${useId()} ${scope}`;
  const open = useSyncExternalStore(
    subscribeConfirm,
    openConfirms,
    openConfirms,
  );
  useLayoutEffect(() => claimConfirms(owner));
  // Not a layout effect: a page that suspends in place runs its cleanup, and has not left.
  useEffect(() => () => dropConfirms(owner), [owner]);
  return open.find((r) => r.owner === undefined || r.owner === owner) ?? null;
}

// A queued request reuses the open dialog, so focus moves to its default button.
function useFocusOnSwap(id: number | null): void {
  const shown = useRef<number | null>(null);
  useEffect(() => {
    if (shown.current !== null && id !== null && id !== shown.current) {
      getPortalContainer()
        .querySelector<HTMLElement>(
          "[data-slot=confirm-dialog] [data-autofocus]",
        )
        ?.focus();
    }
    shown.current = id;
  }, [id]);
}

const guardPassed = (since: number) => Date.now() - since >= ANSWER_GUARD_MS;

/** Whether the request on screen, and then its late content, has shown for `ANSWER_GUARD_MS`. */
function useAnswerGuard(id: number | null) {
  const shown = useRef({ id, at: 0 });
  const loadedAt = useRef(0);
  useLayoutEffect(() => {
    shown.current = { id, at: Date.now() };
  }, [id]);
  const onLoaded = useCallback(() => {
    loadedAt.current = Date.now();
  }, []);
  return {
    answerable: () => guardPassed(shown.current.at),
    loadedLongEnough: () => guardPassed(loadedAt.current),
    onLoaded,
  };
}

const FAILED_MESSAGE = "Something went wrong. Try again.";

type Failure = Readonly<{ id: number; error: ConfirmError }>;

/** Runs request `id`'s action marked as running; null on success. A failure off screen answers false. */
async function attempt(
  { id, options }: ConfirmRequest,
  action: () => Promise<void>,
): Promise<{ error: unknown; onScreen: boolean } | null> {
  setConfirmRunning(id, true);
  try {
    await action();
    settleConfirm(id, true);
    return null;
  } catch (error) {
    console.error("[v1 confirm] action failed: %s", options.title, error);
    const onScreen = currentConfirm()?.id === id;
    if (!onScreen) {
      settleConfirm(id, false);
    }
    return { error, onScreen };
  } finally {
    setConfirmRunning(id, false);
  }
}

type DescribeError = (error: unknown) => ConfirmError | null;

const actionOf = ({ options }: ConfirmRequest) =>
  options.tone === "blocked" ? undefined : options.action;

/** Runs the request's action while busy; a failure shows in the dialog, or in a toast once it is gone. */
function useConfirmAction(describeError: DescribeError) {
  const [busyId, setBusyId] = useState<number | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const run = useCallback(
    async (request: ConfirmRequest) => {
      const { id } = request;
      const action = actionOf(request);
      if (!action) {
        settleConfirm(id, true);
        return;
      }
      setFailure(null);
      setBusyId(id);
      const failed = await attempt(request, action);
      // Another request may be running by now.
      setBusyId((current) => (current === id ? null : current));
      const error = failed && describeError(failed.error);
      if (error && failed?.onScreen) {
        setFailure({ id, error });
      } else if (error) {
        const { title, requestId, persistent } = error;
        const description = request.options.title;
        notify({ kind: "error", title, description, requestId, persistent });
      }
    },
    [describeError],
  );
  return { busyId, failure, run };
}

function followLink({ id, options }: ConfirmRequest): void {
  settleConfirm(id, false);
  if (options.tone === "blocked") {
    options.link?.onSelect();
  }
}

export type ConfirmHostProps = Readonly<{
  /** Words a failed action's error; null shows nothing. The app passes the API error's message and request id. */
  describeError?: DescribeError;
  /** What a request belongs to; a change drops the open ones. The app passes the path. */
  scope?: string;
}>;

const describeAnyError = (): ConfirmError => ({ title: FAILED_MESSAGE });

/** Shows the `confirm()` queue, one request at a time. Mounted beside each v1 page. */
export function ConfirmHost({
  describeError = describeAnyError,
  scope = "",
}: ConfirmHostProps): JSX.Element {
  const request = useRequest(scope);
  const id = request?.id ?? null;
  const { busyId, failure, run } = useConfirmAction(describeError);
  const guard = useAnswerGuard(id);
  useFocusOnSwap(id);
  // Not straight after a request shows: that is the second click of a double click.
  const answer = (then: (request: ConfirmRequest) => void) => () => {
    if (request && guard.answerable()) {
      then(request);
    }
  };
  return (
    <ConfirmDialog
      options={request?.options ?? null}
      id={request?.id}
      busy={id !== null && busyId === id}
      error={failure?.id === id ? failure.error : undefined}
      onConfirm={answer((head) => guard.loadedLongEnough() && void run(head))}
      onDismiss={answer(({ id: headId }) => settleConfirm(headId, false))}
      onLink={answer(followLink)}
      onLoaded={guard.onLoaded}
    />
  );
}
