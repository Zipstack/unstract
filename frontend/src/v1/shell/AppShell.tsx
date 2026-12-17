import type { RailDestination } from "@v1/lib/rail";
import { useSession } from "@v1/lib/session";
import {
  type JSX,
  type MouseEvent,
  type ReactNode,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useLocation } from "react-router-dom";
import { CONTEXT_BAR_SLOT_CLASS, ShellBarsProvider } from "./bars";
import {
  type ShellProduct,
  type UrlResolver,
  visibleGroups,
} from "./destinations";
import { Rail } from "./Rail";
import { TopBar } from "./TopBar";

export type AppShellProps = Readonly<{
  product: ShellProduct;
  resolveUrl: UrlResolver;
  /** Rail destinations this build's plugins provide (`registry.rail`). */
  pluginDestinations: readonly RailDestination[];
  /** The top bar's search control; style it with SIDEBAR_ICON_BUTTON_CLASS. */
  search?: ReactNode;
  /** The top bar's notifications control; style it with SIDEBAR_ICON_BUTTON_CLASS. */
  notifications?: ReactNode;
  children: ReactNode;
}>;

const MAIN_ID = "v1-main";

/** Focus main directly: following `#v1-main` alone would not move focus everywhere. */
function skipToMain(event: MouseEvent<HTMLAnchorElement>): void {
  event.preventDefault();
  document.getElementById(MAIN_ID)?.focus();
}

/**
 * The v1 app shell (frames 586:28 three bars, 587:49 two bars): the top bar,
 * then the rail beside a column of the context bar, the tab bar and <main>.
 * The context bar keeps its 52 even when empty; the tab bar slot has no box
 * of its own, so it takes room only while a page mounts a TabBar. Main is the
 * only part that scrolls.
 */
export function AppShell({
  product,
  resolveUrl,
  pluginDestinations,
  search,
  notifications,
  children,
}: AppShellProps): JSX.Element {
  const { user, organization } = useSession();
  const groups = useMemo(
    () =>
      visibleGroups(product, {
        role: user.role,
        isAdmin: user.isAdmin,
        isStaff: user.isStaff,
        pluginDestinations,
      }),
    [product, user.role, user.isAdmin, user.isStaff, pluginDestinations],
  );
  // State, not refs: the bars re-render into the elements once they attach.
  const [contextBar, setContextBar] = useState<HTMLElement | null>(null);
  const [tabBar, setTabBar] = useState<HTMLElement | null>(null);
  const slots = useMemo(() => ({ contextBar, tabBar }), [contextBar, tabBar]);
  // Main outlives the page, so a new path starts at the top, not where the last was left.
  const main = useRef<HTMLElement>(null);
  const { pathname } = useLocation();
  // biome-ignore lint/correctness/useExhaustiveDependencies: the path is the trigger
  useEffect(() => {
    if (main.current) {
      main.current.scrollTop = 0;
    }
  }, [pathname]);

  return (
    <div
      data-slot="app-shell"
      className="ui:flex ui:h-screen ui:flex-col ui:overflow-hidden ui:bg-background"
    >
      <a
        href={`#${MAIN_ID}`}
        onClick={skipToMain}
        className="ui:sr-only ui:rounded-md ui:bg-card ui:px-3 ui:py-2 ui:text-body-small ui:font-medium ui:text-foreground ui:outline-none ui:focus-visible:focus-ring ui:focus:not-sr-only ui:focus:absolute ui:focus:top-2 ui:focus:left-2 ui:focus:z-50"
      >
        Skip to content
      </a>
      <TopBar product={product} search={search} notifications={notifications} />
      <div className="ui:flex ui:min-h-0 ui:flex-1 ui:overflow-hidden">
        <Rail
          groups={groups}
          orgName={organization.name}
          resolveUrl={resolveUrl}
        />
        <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col ui:overflow-hidden">
          <div
            ref={setContextBar}
            data-slot="context-bar-slot"
            className={CONTEXT_BAR_SLOT_CLASS}
          />
          <div ref={setTabBar} data-slot="tab-bar-slot" />
          <ShellBarsProvider slots={slots}>
            <main
              ref={main}
              id={MAIN_ID}
              tabIndex={-1}
              className="ui:flex ui:min-h-0 ui:flex-1 ui:flex-col ui:overflow-y-auto ui:px-8 ui:py-6 ui:outline-none"
            >
              {children}
            </main>
          </ShellBarsProvider>
        </div>
      </div>
    </div>
  );
}
