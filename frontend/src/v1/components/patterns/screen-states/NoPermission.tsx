import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { Lock } from "lucide-react";
import type { JSX, ReactNode } from "react";
import { RequestId } from "./ErrorState";
import { StatePanel } from "./StatePanel";

export type NoPermissionProps = Readonly<{
  title?: string;
  description?: ReactNode;
  /** `h1` where the gate draws it without the shell; `h2` inside a page. */
  heading?: "h1" | "h2";
  requestId?: string;
}>;

/**
 * Shown instead of a page or section the signed-in user may not open. It has no action:
 * nothing here can grant access.
 */
export function NoPermission({
  title = "You don't have access to this page",
  description = "Ask an admin of this organisation if you need it.",
  heading = "h1",
  requestId,
}: NoPermissionProps): JSX.Element {
  return (
    <StatePanel
      icon={Lock}
      title={title}
      description={
        <>
          {description}
          <RequestId id={requestId} />
        </>
      }
      heading={heading}
      // Announced, as ErrorPanel is: it replaces content a screen reader was waiting for.
      role="alert"
      data-slot="no-permission"
      data-testid={STATE_TEST_IDS.noPermission}
    />
  );
}
