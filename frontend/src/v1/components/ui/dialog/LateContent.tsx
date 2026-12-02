import { InlineAlert } from "@v1/components/ui/feedback";
import {
  Component,
  type JSX,
  type ReactNode,
  Suspense,
  useLayoutEffect,
  useReducer,
} from "react";

// Confirm content that suspends (a lazy part): the dialog shows without it, and the confirm button waits for it.

type LoadEvent = "start" | "end" | "fail";

/** What a `LateContent` reports to its confirm. */
export type OnLoad = (event: LoadEvent) => void;

type Loads = Readonly<{ waits: number; failed: boolean }>;

const STEP: Readonly<Record<LoadEvent, number>> = {
  start: 1,
  end: -1,
  fail: 0,
};

const nextLoads = ({ waits, failed }: Loads, event: LoadEvent): Loads => ({
  waits: waits + STEP[event],
  failed: failed || event === "fail",
});

/** Whether any `LateContent` is suspended or has failed; `onLoaded` runs when the last wait ends. */
export function useLoads(onLoaded?: () => void) {
  const [loads, onLoad] = useReducer(nextLoads, { waits: 0, failed: false });
  const waiting = loads.waits > 0;
  useLayoutEffect(() => (waiting ? onLoaded : undefined), [waiting, onLoaded]);
  return { waiting, failed: loads.failed, onLoad };
}

type LateContentProps = Readonly<{ onLoad: OnLoad; children: ReactNode }>;

// Stands in for content that still loads, and counts as one wait while it does.
function Waiting({ onLoad }: Pick<LateContentProps, "onLoad">) {
  useLayoutEffect(() => {
    onLoad("start");
    return () => onLoad("end");
  }, [onLoad]);
  return null;
}

// Without it, content that fails takes down the page, with whatever was typed there.
class LoadBoundary extends Component<LateContentProps, { failed: boolean }> {
  override state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  override componentDidCatch(): void {
    this.props.onLoad("fail");
  }

  override render(): ReactNode {
    return this.state.failed ? (
      <InlineAlert title="This could not be loaded.">
        Reload the page to try again.
      </InlineAlert>
    ) : (
      this.props.children
    );
  }
}

/** Keeps content that suspends or fails inside the dialog; without it the page is hidden or replaced. */
export function LateContent({
  onLoad,
  children,
}: LateContentProps): JSX.Element {
  return (
    <LoadBoundary onLoad={onLoad}>
      <Suspense fallback={<Waiting onLoad={onLoad} />}>{children}</Suspense>
    </LoadBoundary>
  );
}
