/*
 * Platform (page 17, UN17): one page with five tabs, each a route. P3-T06
 * builds the frame, General and Defaults; Access (P3-T07), API keys
 * (P3-T08) and the Audit log (P3-T09) fill their tabs.
 */

import { ContextBar, TabBar } from "@v1/shell";
import { type JSX, useCallback, useEffect, useRef } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { DefaultsTab } from "./defaults/DefaultsTab";
import { GeneralTab } from "./general/GeneralTab";
import { type LeaveCheck, LeaveGuardContext } from "./shared/leaveGuard";
import { PLATFORM_TABS, type PlatformTab, tabFromPath, tabPath } from "./tabs";

const SHELL_TABS = PLATFORM_TABS.map(({ value, label }) => ({ value, label }));

/** A tab whose task has not landed yet; the page is not live until every one has (D9). */
function PendingTab({ label }: Readonly<{ label: string }>): JSX.Element {
  return (
    <p
      className="ui:m-0 ui:text-body-small ui:text-muted-foreground"
      data-testid="platform-tab-pending"
    >
      {label} is not built yet.
    </p>
  );
}

function TabContent({ tab }: Readonly<{ tab: PlatformTab }>): JSX.Element {
  switch (tab) {
    case "general":
      return <GeneralTab />;
    case "defaults":
      return <DefaultsTab />;
    default:
      return (
        <PendingTab
          label={PLATFORM_TABS.find((t) => t.value === tab)?.label ?? tab}
        />
      );
  }
}

/**
 * The tabs select on mousedown and again on focus, so one click asks twice,
 * and the focus the confirm dialog hands back to the tab asks once more after
 * Cancel. One question at a time; after a refusal, a request for that tab
 * counts only once the user presses or types again.
 */
function useTabSwitch(
  current: string,
  /** Resolves false when the user chose to stay. */
  leave: (next: string) => Promise<boolean>,
): (next: string) => void {
  const asking = useRef(false);
  const refused = useRef<string | null>(null);
  useEffect(() => {
    const clear = () => {
      refused.current = null;
    };
    window.addEventListener("pointerdown", clear, true);
    window.addEventListener("keydown", clear, true);
    return () => {
      window.removeEventListener("pointerdown", clear, true);
      window.removeEventListener("keydown", clear, true);
    };
  }, []);
  return (next) => {
    if (next === current || asking.current || refused.current === next) {
      return;
    }
    asking.current = true;
    void leave(next)
      .then((left) => {
        refused.current = left ? null : next;
      })
      .finally(() => {
        asking.current = false;
      });
  };
}

export function PlatformPage(): JSX.Element {
  const orgName = useParams().orgName ?? "";
  const navigate = useNavigate();
  const tab = tabFromPath(useLocation().pathname);
  const check = useRef<LeaveCheck | null>(null);
  const register = useCallback((next: LeaveCheck | null) => {
    check.current = next;
  }, []);
  const switchTab = useTabSwitch(tab, async (next) => {
    if (!(await (check.current?.() ?? true))) {
      return false;
    }
    navigate(tabPath(orgName, next as PlatformTab));
    return true;
  });
  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="platform-page">
      <ContextBar title="Platform" />
      <TabBar
        label="Platform sections"
        tabs={SHELL_TABS}
        value={tab}
        onValueChange={switchTab}
      />
      <LeaveGuardContext value={register}>
        <TabContent tab={tab} />
      </LeaveGuardContext>
    </div>
  );
}
