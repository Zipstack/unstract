import { useLeaveGuard } from "@v1/components/patterns/form";
import { confirm } from "@v1/components/ui/dialog";
import { createContext, useContext, useEffect } from "react";

/** Asks before leaving the tab; resolves true when leaving is fine. */
export type LeaveCheck = () => Promise<boolean>;

/** Set by the Platform page: a tab registers its check, and the page awaits it before switching tabs. */
export const LeaveGuardContext = createContext<
  ((check: LeaveCheck | null) => void) | null
>(null);

const askToDiscard = () =>
  confirm({
    title: "Discard unsaved changes?",
    description: "Your changes on this tab have not been saved.",
    confirmLabel: "Discard changes",
  });

/**
 * While `dirty`, the browser asks before the tab closes, and the Platform
 * page asks before it switches to another tab.
 */
export function useRegisterLeaveGuard(dirty: boolean): void {
  const register = useContext(LeaveGuardContext);
  const check = useLeaveGuard(dirty, askToDiscard);
  useEffect(() => {
    register?.(check);
    return () => register?.(null);
  }, [register, check]);
}
