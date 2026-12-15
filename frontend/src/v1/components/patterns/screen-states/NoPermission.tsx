import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { Lock } from "lucide-react";
import type { JSX, ReactNode } from "react";
import { StatePanel } from "./StatePanel";

export type NoPermissionProps = Readonly<{
  title?: string;
  description?: ReactNode;
}>;

/**
 * Shown instead of a page the signed-in user may not open. It has no action:
 * nothing here can grant access. The gate draws it without the shell, so the
 * title is the page's `h1`.
 */
export function NoPermission({
  title = "You don't have access to this page",
  description = "Ask an admin of this organisation if you need it.",
}: NoPermissionProps): JSX.Element {
  return (
    <StatePanel
      icon={Lock}
      title={title}
      description={description}
      heading="h1"
      data-slot="no-permission"
      data-testid={STATE_TEST_IDS.noPermission}
    />
  );
}
