/*
 * Loads the session once per page load and guards every v1 page with it.
 * v1 shares v0's cookies, so a user signed in on v0 is signed in here too.
 * Sign-in and organisation selection are reached by URL, so either version can
 * serve them; the error page is still v0's.
 */
import { type UseQueryResult, useQuery } from "@tanstack/react-query";
import { resolveUrl } from "@v1/app/api";
import type { PageKey, RouteAccess } from "@v1/app/registry/types";
import { V1ErrorBoundary } from "@v1/app/V1ErrorBoundary";
import { QueryView } from "@v1/components/patterns/QueryView";
import {
  ErrorState,
  LoadingDetail,
  NoPermission,
} from "@v1/components/patterns/screen-states";
import { Button } from "@v1/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from "@v1/components/ui/dialog";
import { identifyUser } from "@v1/lib/analytics";
import { isSigningOut } from "@v1/lib/browserStorage";
import { documentStudioHome, selectedProduct } from "@v1/lib/landing";
import {
  CHOOSE_ORGANIZATION_PATH,
  SIGN_IN_PATH,
  sessionEndedPath,
} from "@v1/lib/organizations";
import { type GateSlotId, Slot } from "@v1/lib/plugins";
import { type Session, SessionProvider } from "@v1/lib/session";
import { registry } from "@v1/plugins";
import { setOrganizationId } from "@v1/services/context";
import {
  currentSessionOrganization,
  loadSession,
  type SessionLoad,
  sessionKeys,
  signOutAndLeave,
  storeSelectedProduct,
} from "@v1/services/session";
import {
  AppShell,
  type ShellProduct,
  SIDEBAR_ICON_BUTTON_CLASS,
  type UrlResolver,
} from "@v1/shell";
import { GlobalSearch } from "@v1/shell/search";
import { useOldVersionStore } from "@v1/stores/oldVersion";
import { type JSX, type ReactNode, Suspense, useEffect, useState } from "react";
import { matchPath, Navigate, useLocation, useParams } from "react-router-dom";
import { type GuardDecision, guardRoute } from "./guard";

const LOADING = (
  <div className="ui:p-6">
    <LoadingDetail />
  </div>
);

// A gate whose plugin fails to load stays closed rather than skip its check.
const GATE_FAILED = (
  <div className="ui:p-6">
    <ErrorState
      title="This page could not be loaded."
      onRetry={() => window.location.reload()}
      retryLabel="Reload"
    />
  </div>
);

// Before the page renders, so its first org-scoped query has the organisation.
function applySession(session: Session): void {
  setOrganizationId(session.organization.id);
  useOldVersionStore.getState().setUser(session.user.id);
  identifyUser(session);
}

async function loadAndApply({
  signal,
}: Readonly<{ signal: AbortSignal }>): Promise<SessionLoad> {
  // Before the session is read, so its last-used product is the one this login asked for.
  const product = selectedProduct(window.location.search);
  if (product) {
    await storeSelectedProduct(product, { signal });
  }
  const load = await loadSession({ signal });
  if (load.kind === "signed-in") {
    applySession(load.session);
  }
  return load;
}

/** Once per page load: signing in, out or to another organisation reloads the page. */
export function useSessionLoad(): UseQueryResult<SessionLoad> {
  return useQuery({
    queryKey: sessionKeys.current(),
    queryFn: loadAndApply,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: Number.POSITIVE_INFINITY,
  });
}

// The rail names pages by plain string (shell/ may not import app/);
// resolveUrl gives null for a key that is not a declared page.
const resolveRailUrl: UrlResolver = (page, pattern, params) =>
  resolveUrl(page as PageKey, pattern, params);

/**
 * The page's own error boundary and loading state. Inside the shell when the
 * page has one, so a page error leaves the rail and top bar standing.
 */
function PageFrame({ children }: Readonly<{ children: ReactNode }>) {
  const { pathname } = useLocation();
  return (
    <V1ErrorBoundary resetKey={pathname}>
      <Suspense fallback={LOADING}>{children}</Suspense>
    </V1ErrorBoundary>
  );
}

/** A cloud gate: waits while its plugin loads, and stays closed if it fails. */
function Gate({
  id,
  page,
  fallback,
}: Readonly<{ id: GateSlotId; page: ReactNode; fallback: ReactNode }>) {
  return (
    <Slot
      id={id}
      props={{ children: page }}
      fallback={fallback}
      loading={LOADING}
      failed={GATE_FAILED}
    />
  );
}

/**
 * A gate that withholds the page shows its own screen without the shell. The
 * shell sits inside both gates, so moving between platform-admin and other
 * pages remounts it. The shell has its own error boundary inside the gates,
 * as the page has, so neither one's error is reported as a gate plugin's, and
 * navigating clears it: the gate's boundary resets only when its plugin does.
 */
function SignedIn({
  session,
  platformAdmin,
  shell,
  children,
}: Readonly<{
  session: Session;
  platformAdmin: boolean;
  shell: ShellProduct | null;
  children: ReactNode;
}>) {
  const { pathname } = useLocation();
  const framed = <PageFrame>{children}</PageFrame>;
  const page = shell ? (
    <V1ErrorBoundary resetKey={pathname}>
      <AppShell
        product={shell}
        resolveUrl={resolveRailUrl}
        pluginDestinations={registry.rail}
        search={
          shell.search && (
            <GlobalSearch
              source={shell.search}
              resolveUrl={resolveUrl}
              triggerClassName={SIDEBAR_ICON_BUTTON_CLASS}
            />
          )
        }
      >
        {framed}
      </AppShell>
    </V1ErrorBoundary>
  ) : (
    framed
  );
  const allowed = platformAdmin ? (
    <Gate id="route.platform-admin" page={page} fallback={<NoPermission />} />
  ) : (
    page
  );
  return (
    <SessionProvider session={session}>
      <Gate id="route.entitlement" page={allowed} fallback={allowed} />
    </SessionProvider>
  );
}

/** A page the guard allows: as a guest, or signed in behind the cloud gates. */
function Allowed({
  load,
  platformAdmin,
  shell,
  children,
}: Readonly<{
  load: SessionLoad;
  platformAdmin: boolean;
  shell: ShellProduct | null;
  children: ReactNode;
}>) {
  if (load.kind !== "signed-in") {
    return (
      <SessionProvider session={null}>
        <PageFrame>{children}</PageFrame>
      </SessionProvider>
    );
  }
  return (
    <SignedIn
      session={load.session}
      platformAdmin={platformAdmin}
      shell={shell}
    >
      {children}
    </SignedIn>
  );
}

type Outcome = Readonly<{
  decision: GuardDecision;
  load: SessionLoad;
  shell: ShellProduct | null;
  children: ReactNode;
}>;

function Decided({ decision, load, shell, children }: Outcome): ReactNode {
  const location = useLocation();
  switch (decision) {
    case "sign-in":
      return <Navigate to={SIGN_IN_PATH} state={{ from: location }} replace />;
    // The sign-in page sends a signed-in user to their current organisation's home.
    case "enter-app":
    case "other-organization":
      return load.kind === "signed-in" &&
        matchPath(SIGN_IN_PATH, location.pathname) ? (
        <EnterApp session={load.session} />
      ) : (
        <Navigate to={SIGN_IN_PATH} replace />
      );
    case "no-permission":
      return <NoPermission />;
    case "allow":
    case "platform-admin":
      return (
        <Allowed
          load={load}
          platformAdmin={decision === "platform-admin"}
          shell={shell}
        >
          {children}
        </Allowed>
      );
    default:
      // A new decision fails to compile here rather than open the page.
      return decision satisfies never;
  }
}

// A full load, so no cached session outlives the page it leaves for; replace, as it never showed.
function Leave({ to }: Readonly<{ to: string }>): JSX.Element {
  useEffect(() => {
    window.location.replace(to);
  }, [to]);
  return LOADING;
}

/** A signed-in visitor on the sign-in page: to their product's home, by default Document Studio's. */
function EnterApp({ session }: Readonly<{ session: Session }>): JSX.Element {
  const { search } = useLocation();
  // The cached session outlives a sign-out that is still leaving the page.
  if (isSigningOut()) {
    return LOADING;
  }
  return (
    <Slot
      id="landing.home"
      props={{
        session,
        // The query's own, in case storing it failed.
        product: selectedProduct(search) ?? session.lastProduct ?? null,
      }}
      fallback={<Leave to={documentStudioHome(session.organization.name)} />}
      loading={LOADING}
    />
  );
}

const NO_ACCESS = {
  "access-removed": "You no longer have access to this organisation.",
  "no-organization": "Your account does not belong to any organisation.",
} as const;

/** Signed in with no organisation to enter: signing in again starts afresh. */
function NoAccess({
  kind,
  requestId,
}: Readonly<{ kind: keyof typeof NO_ACCESS; requestId?: string }>) {
  const [leaving, setLeaving] = useState(false);
  // One sign-out per page: a second click could skip the provider's sign-out.
  const signOut = () => {
    setLeaving(true);
    void signOutAndLeave();
  };
  if (leaving) {
    return LOADING;
  }
  return (
    <div className="ui:p-6">
      <ErrorState
        title={NO_ACCESS[kind]}
        requestId={requestId}
        onRetry={signOut}
        retryLabel="Sign out"
      />
    </div>
  );
}

type Stop = Exclude<SessionLoad, Readonly<{ kind: "signed-in" | "guest" }>>;

/** A load that stops before any page. */
function Stopped({ load }: Readonly<{ load: Stop }>): JSX.Element {
  switch (load.kind) {
    case "ended":
      return <Leave to={sessionEndedPath(load.body)} />;
    case "choose-organization":
      return (
        <Navigate
          to={CHOOSE_ORGANIZATION_PATH}
          state={load.organizations}
          replace
        />
      );
    default:
      return (
        <NoAccess
          kind={load.kind}
          requestId={
            load.kind === "access-removed" ? load.requestId : undefined
          }
        />
      );
  }
}

function useOrganizationCheck(id: string) {
  const { data, isError, isFetching, refetch } = useQuery({
    queryKey: sessionKeys.organization(),
    queryFn: ({ signal }) => currentSessionOrganization({ signal }),
    initialData: id,
    staleTime: Number.POSITIVE_INFINITY,
    refetchOnMount: "always",
  });
  useEffect(() => {
    const check = () => void refetch();
    window.addEventListener("focus", check);
    return () => window.removeEventListener("focus", check);
  }, [refetch]);
  const differs = data !== null && data !== id;
  // Kept until reload: the page's cache may hold the other organisation's data.
  const [switched, setSwitched] = useState(false);
  if (differs && !switched) {
    setSwitched(true);
  }
  return { switched: switched || differs, isError, isFetching, refetch };
}

/** Covers the page, which stays mounted; closing it checks again too, as only a confirmed organisation may close it. */
function Unconfirmed({
  open,
  checking,
  onRetry,
}: Readonly<{ open: boolean; checking: boolean; onRetry: () => void }>) {
  return (
    <Dialog
      open={open}
      busy={checking}
      dismissible={false}
      onOpenChange={(next) => next || onRetry()}
    >
      <DialogContent size="sm" role="alertdialog">
        <DialogHeader
          title="Could not confirm your organisation."
          titleSize="section"
          description="Check it again before you go on."
        />
        <DialogFooter>
          <Button size="lg" loading={checking} onClick={onRetry}>
            Retry
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * For a page whose URL names no organisation, which neither the guard nor the
 * backend can check: closes the page if another tab switched the session's
 * organisation, and covers it while that cannot be confirmed.
 */
function SameOrganization({
  id,
  children,
}: Readonly<{ id: string; children: ReactNode }>): ReactNode {
  const { switched, isError, isFetching, refetch } = useOrganizationCheck(id);
  if (switched) {
    return (
      <ErrorState
        title="Your organisation was changed in another tab."
        onRetry={() => window.location.reload()}
        retryLabel="Reload"
      />
    );
  }
  return (
    <>
      {children}
      <Unconfirmed
        open={isError}
        checking={isFetching}
        onRetry={() => void refetch()}
      />
    </>
  );
}

function Guarded({
  access,
  load,
  shell,
  children,
}: Readonly<{
  access: RouteAccess;
  load: SessionLoad;
  shell: ShellProduct | null;
  children: ReactNode;
}>) {
  const urlOrganization = useParams().orgName;
  const { pathname } = useLocation();
  // The picker itself: redirecting there again would loop.
  if (
    load.kind === "choose-organization" &&
    matchPath(CHOOSE_ORGANIZATION_PATH, pathname)
  ) {
    return (
      <Allowed load={load} platformAdmin={false} shell={null}>
        {children}
      </Allowed>
    );
  }
  if (load.kind !== "signed-in" && load.kind !== "guest") {
    return <Stopped load={load} />;
  }
  const session = load.kind === "signed-in" ? load.session : null;
  const decision = guardRoute({ access, session, urlOrganization });
  return (
    <Decided decision={decision} load={load} shell={shell}>
      {session && urlOrganization === undefined ? (
        <SameOrganization id={session.organization.id}>
          {children}
        </SameOrganization>
      ) : (
        children
      )}
    </Decided>
  );
}

export type RouteGateProps = Readonly<{
  access: RouteAccess;
  /** The product whose shell frames a signed-in page; null for none. */
  shell: ShellProduct | null;
  children: ReactNode;
}>;

/** Renders `children` (a page) once the session allows it, else redirects or explains. */
export function RouteGate({
  access,
  shell,
  children,
}: RouteGateProps): JSX.Element {
  const load = useSessionLoad();
  return (
    <QueryView query={load} loading={LOADING}>
      {(found) => (
        <Guarded access={access} load={found} shell={shell}>
          {children}
        </Guarded>
      )}
    </QueryView>
  );
}
