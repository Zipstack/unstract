import { InlineCode } from "@v1/components/ui/code";
import { InlineAlert } from "@v1/components/ui/feedback";
import { ACTION_ICONS, STATUS_ICONS } from "@v1/lib/icons";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import type { JSX, ReactNode } from "react";
import { StatePanel } from "./StatePanel";

export type ErrorStateProps = Readonly<{
  /** The cause in plain language ("Couldn't load the run history"). */
  title: ReactNode;
  /** More detail under the cause. */
  children?: ReactNode;
  /** Shown for support as "Request ID <id>". */
  requestId?: string;
  onRetry: () => void;
  retryLabel?: string;
  className?: string;
}>;

/**
 * A section that failed: an alert above the content it concerns, with Retry.
 * Announced at once, as every InlineAlert error is.
 */
export function ErrorState({
  title,
  children,
  requestId,
  onRetry,
  retryLabel,
  className,
}: ErrorStateProps): JSX.Element {
  return (
    <InlineAlert
      title={title}
      onRetry={onRetry}
      retryLabel={retryLabel}
      className={className}
      data-testid={STATE_TEST_IDS.error}
    >
      {children || requestId ? (
        <>
          {children}
          <RequestId id={requestId} />
        </>
      ) : null}
    </InlineAlert>
  );
}

export type ErrorPanelProps = Readonly<{
  /** The cause in plain language ("We couldn't load your projects"). */
  title: string;
  description: ReactNode;
  /** Shown for support under the description, as on `ErrorState`. */
  requestId?: string;
  onRetry: () => void;
  retryLabel?: string;
}>;

/**
 * A page whose first load failed, so there is no content to sit above: the
 * empty-state pattern, where the glyph and the copy carry the failure and the
 * primary action is Retry. Announced at once, as the inline form is.
 */
export function ErrorPanel({
  title,
  description,
  requestId,
  onRetry,
  retryLabel = "Retry",
}: ErrorPanelProps): JSX.Element {
  return (
    <StatePanel
      icon={STATUS_ICONS.error}
      title={title}
      description={
        <>
          {description}
          <RequestId id={requestId} />
        </>
      }
      action={{
        label: retryLabel,
        icon: ACTION_ICONS.refresh,
        onSelect: onRetry,
      }}
      role="alert"
      data-slot="error-panel"
      data-testid={STATE_TEST_IDS.error}
    />
  );
}

export function RequestId({
  id,
}: Readonly<{ id?: string }>): JSX.Element | null {
  return id ? (
    <span className="ui:block">
      Request ID <InlineCode variant="plain">{id}</InlineCode>
    </span>
  ) : null;
}
