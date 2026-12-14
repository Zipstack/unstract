import { InlineAlert } from "@v1/components/ui/feedback";
import type { JSX } from "react";

/** The identity provider's roles did not load: without them nothing can be sent. */
export function RolesUnavailable({
  onRetry,
}: Readonly<{ onRetry: () => void }>): JSX.Element {
  return (
    <InlineAlert
      title="Could not load the roles"
      onRetry={onRetry}
      data-testid="access-roles-unavailable"
    >
      A role is needed before anything can be sent.
    </InlineAlert>
  );
}
