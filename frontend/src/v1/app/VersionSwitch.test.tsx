import { CancelledError } from "@tanstack/react-query";
import {
  act,
  configure,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setOldVersion } from "@v1/app/api";
import { DEMO_PAGES } from "@v1/app/registry/entries";
import { buildLiveRegistry, type LiveRegistry } from "@v1/app/registry/live";
import { confirm } from "@v1/components/ui/dialog";
import { setNotifier, toast } from "@v1/lib/notify";
import { oldVersionStorageKey } from "@v1/lib/oldVersion";
import { useSession } from "@v1/lib/session";
import { ApiError } from "@v1/services/errors";
import { useOldVersionStore } from "@v1/stores/oldVersion";
import { HttpResponse, makeSession, http as mock, mockApi } from "@v1/test";
import { sessionHandlers } from "@v1/test/fixtures/session";
import { useEffect } from "react";
import {
  MemoryRouter,
  type NavigateFunction,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { v1QueryClient } from "./V1App";
import { VersionSwitch } from "./VersionSwitch";

// The version each page view is tagged with.
const versions = vi.hoisted((): string[] => []);
// Holds DEMO-PENDING's chunk until a test releases it.
const pendingChunk = vi.hoisted(() => {
  let release: () => void = () => undefined;
  const loaded = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { loaded, release: () => release() };
});
// v1 pages load the session first, and the first v1 render loads its chunks: past findBy's 1 s default under coverage.
configure({ asyncUtilTimeout: 3000 });

// Core tests render without plugins, whatever the build's distribution.
vi.mock("@v1/plugins", async () => {
  const { buildRegistry, makeSlot } = await import("@v1/lib/plugins");
  const registry = buildRegistry([], "oss");
  return { registry, PluginSlot: makeSlot(registry, () => undefined) };
});

vi.mock("@v1/lib/analytics", () => ({
  registerUiVersion: (version: string) => versions.push(version),
  identifyUser: () => undefined,
}));

/** The user v1's session load finds, in the organisation the URLs name. */
const signedIn = (org = "acme") =>
  sessionHandlers(
    makeSession({
      user: { id: "7" },
      organization: { id: "org_7", urlName: org },
    }),
  );

// Test-only pages beside the real demo ones: one that fails to render on its
// sub-route, one whose chunk is gone after a deploy, and two that count.
vi.mock("./pages", async (importOriginal) => {
  const real = await importOriginal<typeof import("./pages")>();
  const { lazy, useState } = await import("react");
  const { useLocation } = await import("react-router-dom");
  const { ContextBar, TabBar } = await import("@v1/shell");
  /** A page with its title in the context bar and one tab named after it. */
  const titled = (title: string) =>
    function TitledPage() {
      return (
        <div data-testid={title}>
          <ContextBar title={title} />
          <TabBar
            label={`${title} tabs`}
            tabs={[{ value: "one", label: `${title} tab` }]}
            value="one"
            onValueChange={() => undefined}
          />
          {title} content
        </div>
      );
    };
  function FlakyPage() {
    if (useLocation().pathname.endsWith("/details")) {
      throw new Error("render failed");
    }
    return <div data-testid="v1-flaky">flaky queue</div>;
  }
  /** Two pages with the same markup and state, but each its own component. */
  const counter = (name: string) =>
    function CounterPage() {
      const [count, setCount] = useState(0);
      return (
        <button type="button" onClick={() => setCount(count + 1)}>
          {name} count {count}
        </button>
      );
    };
  return {
    PAGE_COMPONENTS: {
      ...real.PAGE_COMPONENTS,
      "DEMO-FLAKY": lazy(async () => ({ default: FlakyPage })),
      "DEMO-COUNT-A": lazy(async () => ({ default: counter("a") })),
      "DEMO-COUNT-B": lazy(async () => ({ default: counter("b") })),
      "DEMO-TITLED": lazy(async () => ({ default: titled("First page") })),
      "DEMO-PENDING": lazy(() =>
        pendingChunk.loaded.then(() => ({ default: titled("Second page") })),
      ),
      "DEMO-CHUNK": lazy(() =>
        Promise.reject(
          new TypeError(
            "Failed to fetch dynamically imported module: /assets/gone.js",
          ),
        ),
      ),
    },
  };
});

const demo = buildLiveRegistry({
  devRoutes: true,
  distribution: "oss",
  storage: null,
});
const cloudDemo = buildLiveRegistry({
  devRoutes: true,
  distribution: "cloud",
  storage: null,
});
const empty: LiveRegistry = { pages: [], entries: [] };

/** Every pathname the router passes through, and a handle to navigate. */
let visited: string[] = [];
let navigate: NavigateFunction = () => undefined;

function Where() {
  const { pathname } = useLocation();
  navigate = useNavigate();
  useEffect(() => {
    visited.push(pathname);
  }, [pathname]);
  return <output data-testid="where">{pathname}</output>;
}

/** Stands in for v0's routes. */
const v0 = (
  <Routes>
    <Route path="/:orgName/v0-demo" element={<p data-testid="v0">v0 demo</p>} />
    <Route
      path="/:orgName/v0-demo-review"
      element={<p data-testid="v0">v0 review</p>}
    />
    <Route path="*" element={<p data-testid="v0">v0 other</p>} />
  </Routes>
);

const DELETE = {
  title: "Delete the profile?",
  description: "Workflows using it fail.",
  confirmLabel: "Delete",
} as const;

// Confirm content that needs the page's session.
function SignedInAs() {
  return <span>Signed in as {useSession().user.email}</span>;
}

function renderAt(
  path: string | string[],
  {
    registry = demo,
    userId = "7",
  }: { registry?: LiveRegistry; userId?: string | number | null } = {},
) {
  const entries = Array.isArray(path) ? path : [path];
  const view = (user: string | number | null) => (
    <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
      <Where />
      <VersionSwitch registry={registry} userId={user}>
        {v0}
      </VersionSwitch>
    </MemoryRouter>
  );
  const result = render(view(userId));
  return {
    ...result,
    setUser: (user: string | number | null) => result.rerender(view(user)),
  };
}

const where = () => screen.getByTestId("where").textContent;

// Load the lazy v1 modules once, so a test's wait is not spent loading them.
beforeAll(() => Promise.all([import("./V1App"), import("@v1/pages/demo")]));

beforeEach(() => {
  visited = [];
  versions.length = 0;
  window.localStorage.clear();
  window.sessionStorage.clear();
  useOldVersionStore.setState({ userId: null, oldVersion: null, chosen: {} });
  // Each test is a fresh page load: v1 loads the session again.
  v1QueryClient.clear();
  // The demo page lists adapters (UN-4313).
  mockApi(
    ...signedIn(),
    mock.get("/api/v1/unstract/:org/adapter/", () => HttpResponse.json([])),
  );
});

describe("VersionSwitch", () => {
  it("with an empty registry renders v0 for every URL, including v0 URLs of demo pages", () => {
    for (const path of ["/acme/v0-demo", "/acme/v1-demo", "/acme/workflows"]) {
      const { unmount } = renderAt(path, { registry: empty });
      expect(screen.getByTestId("v0")).toBeTruthy();
      expect(where()).toBe(path);
      unmount();
    }
  });

  it("renders v0 for an unregistered URL", () => {
    renderAt("/acme/workflows");
    expect(screen.getByTestId("v0").textContent).toBe("v0 other");
  });

  it("renders a registered page as its own v1 tree, and redirects its v0 URL there", async () => {
    renderAt("/acme/v0-demo?x=1");
    expect(await screen.findByTestId("v1-demo")).toBeTruthy();
    expect(where()).toBe("/acme/v1-demo");
    expect(screen.queryByTestId("v0")).toBeNull();
    expect(
      screen.getByTestId("v1-demo").closest("[data-ui-version='v1']"),
    ).not.toBeNull();
  });

  it("renders the LLMWhisperer demo page in the LLMWhisperer shell", async () => {
    renderAt("/llm-whisperer/acme/v1-demo", { registry: cloudDemo });
    expect(await screen.findByTestId("v1-demo-llmw")).toBeTruthy();
    expect(screen.getByRole("banner")).toHaveTextContent("LLMWhisperer");
    expect(screen.getByRole("banner")).not.toHaveTextContent("Document Studio");
  });

  it("redirects the LLMWhisperer demo page's v0 URL to it", async () => {
    renderAt("/llm-whisperer/acme/v0-demo", { registry: cloudDemo });
    expect(await screen.findByTestId("v1-demo-llmw")).toBeTruthy();
    expect(where()).toBe("/llm-whisperer/acme/v1-demo");
    expect(screen.queryByTestId("v0")).toBeNull();
  });

  it("a redirect replaces the history entry, so Back skips the v0 URL", async () => {
    renderAt(["/acme/start", "/acme/v0-demo"]);
    await screen.findByTestId("v1-demo");
    act(() => {
      navigate(-1);
    });
    expect(where()).toBe("/acme/start");
  });

  it("Human Review round trip: old version maps to v0 and back, with no reload", async () => {
    const user = userEvent.setup();
    // v0's session gives the id as a number.
    renderAt("/acme/v1-demo-review/details", { userId: 7 });
    await user.click(
      await screen.findByRole("button", { name: "Switch to old version" }),
    );

    // The v1-only sub-route lands on its nearest v0 route.
    expect(where()).toBe("/acme/v0-demo-review");
    expect(screen.getByTestId("v0").textContent).toBe("v0 review");
    expect(window.localStorage.getItem(oldVersionStorageKey("7"))).toBe("true");

    // v0's "Switch to new version" control calls the public entry.
    act(() => {
      expect(setOldVersion(false)).toBe(true);
    });
    expect(where()).toBe("/acme/v1-demo-review");
    expect(await screen.findByTestId("v1-demo-review")).toBeTruthy();
    expect(window.localStorage.getItem(oldVersionStorageKey("7"))).toBeNull();
  });

  it("demo tabs keep an encoded org name in one segment", async () => {
    const user = userEvent.setup();
    mockApi(...signedIn("a/b"));
    renderAt("/a%2Fb/v1-demo-review");
    await user.click(await screen.findByRole("tab", { name: "Details" }));
    expect(where()).toBe("/a%2Fb/v1-demo-review/details");
    expect(screen.getByTestId("v1-demo-review")).toBeTruthy();
  });

  it("a stored old-version choice applies on load (re-login)", () => {
    window.localStorage.setItem(oldVersionStorageKey("7"), "true");
    renderAt("/acme/v1-demo-review");
    expect(where()).toBe("/acme/v0-demo-review");
    expect(screen.getByTestId("v0")).toBeTruthy();
  });

  it("on reload, applies the last user's choice before the session loads", () => {
    useOldVersionStore.setState({ userId: "7", oldVersion: true });
    renderAt("/acme/v1-demo-review", { userId: null });
    expect(where()).toBe("/acme/v0-demo-review");
    expect(screen.queryByTestId("v1-demo-review")).toBeNull();
  });

  it("the preference does nothing on a page without the toggle", async () => {
    window.localStorage.setItem(oldVersionStorageKey("7"), "true");
    renderAt("/acme/v0-demo");
    expect(await screen.findByTestId("v1-demo")).toBeTruthy();
  });

  it("keeps Human Review's v0 URL on v0 until the user is known, then applies their choice", async () => {
    const { setUser } = renderAt("/acme/v0-demo-review", { userId: null });
    expect(screen.getByTestId("v0")).toBeTruthy();
    expect(where()).toBe("/acme/v0-demo-review");

    setUser("7");
    expect(await screen.findByTestId("v1-demo-review")).toBeTruthy();
    expect(where()).toBe("/acme/v1-demo-review");
  });

  it("on a load that starts on a v1 URL, v1's own session supplies the user, so the toggle works", async () => {
    // v0 loads its session only on v0 routes, so the switch gets no userId here.
    const user = userEvent.setup();
    renderAt("/acme/v1-demo-review", { userId: null });
    await user.click(
      await screen.findByRole("button", { name: "Switch to old version" }),
    );
    expect(where()).toBe("/acme/v0-demo-review");
    expect(window.localStorage.getItem(oldVersionStorageKey("7"))).toBe("true");
  });

  it("tags page views with the version on screen", async () => {
    renderAt("/acme/workflows");
    expect(versions).toEqual(["v0"]);
    act(() => {
      navigate("/acme/v1-demo");
    });
    expect(await screen.findByTestId("v1-demo")).toBeTruthy();
    expect(versions).toEqual(["v0", "v1"]);
  });

  it("treats an empty user id as signed out, keeping the last user's choice", () => {
    window.localStorage.setItem(oldVersionStorageKey("7"), "true");
    useOldVersionStore.setState({ userId: "7", oldVersion: true });
    renderAt("/acme/v1-demo-review", { userId: "" });
    expect(where()).toBe("/acme/v0-demo-review");
  });

  it("is per user: another user signing in never passes through the previous user's old version", async () => {
    window.localStorage.setItem(oldVersionStorageKey("7"), "true");
    useOldVersionStore.setState({ userId: "7", oldVersion: true });
    renderAt("/acme/v1-demo-review", { userId: "8" });
    expect(await screen.findByTestId("v1-demo-review")).toBeTruthy();
    expect(visited).not.toContain("/acme/v0-demo-review");
  });

  it("mounts the Toaster with the v1 tree, so notify() shows a toast only while v1 renders", async () => {
    renderAt("/acme/v1-demo");
    await screen.findByTestId("v1-demo");
    act(() => {
      toast.success("Saved", { persistent: true });
    });
    expect(screen.getByText("Saved")).toBeTruthy();

    // Moving to a v0 screen unmounts the v1 tree and its Toaster: notify()
    // falls back to the console.
    act(() => {
      navigate("/acme/workflows");
    });
    expect(screen.getByTestId("v0").textContent).toBe("v0 other");
    expect(screen.queryByText("Saved")).toBeNull();
    const log = vi.spyOn(console, "info").mockImplementation(() => undefined);
    expect(toast.success("After v1")).toBeUndefined();
    expect(log).toHaveBeenCalledWith("[v1 notify] After v1");
  });

  it("mounts the ConfirmHost inside the page's gate, so confirm content can read the session", async () => {
    renderAt("/acme/v1-demo");
    await screen.findByTestId("v1-demo");
    act(() => {
      void confirm({
        title: "Leave the demo?",
        description: "Nothing on it is saved.",
        details: <SignedInAs />,
        confirmLabel: "Leave",
      });
    });
    const dialog = await screen.findByRole("alertdialog", {
      name: "Leave the demo?",
    });
    expect(dialog.textContent).toContain("Signed in as ");
  });

  it("shows a failed confirm action's API message and request id in the dialog", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const user = userEvent.setup();
    renderAt("/acme/v1-demo");
    await screen.findByTestId("v1-demo");
    const failure = new ApiError({
      kind: "client",
      message: "It is in use.",
      requestId: "req-7",
    });
    act(() => {
      void confirm({ ...DELETE, action: () => Promise.reject(failure) });
    });
    const dialog = await screen.findByRole("alertdialog");
    // Past the answer guard that ignores a click straight after the dialog shows.
    vi.setSystemTime(Date.now() + 60_000);
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "It is in use.Request ID req-7",
    );
    vi.useRealTimers();
  });

  it.each([
    ["a cancelled request", new CancelledError()],
    [
      "an expired session",
      new ApiError({ kind: "unauthenticated", message: "Session expired." }),
    ],
  ])("shows no error in the dialog when a confirm action ends on %s", async (_what, failure) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const user = userEvent.setup();
    renderAt("/acme/v1-demo");
    await screen.findByTestId("v1-demo");
    act(() => {
      void confirm({ ...DELETE, action: () => Promise.reject(failure) });
    });
    const dialog = await screen.findByRole("alertdialog");
    vi.setSystemTime(Date.now() + 60_000);
    const action = within(dialog).getByRole("button", { name: "Delete" });
    await user.click(action);
    await waitFor(() => expect(log).toHaveBeenCalled());
    expect(action).not.toHaveAttribute("aria-busy");
    expect(within(dialog).queryByRole("alert")).toBeNull();
    vi.useRealTimers();
  });

  it("closes an open confirm, answered false, when the user moves to another URL of the same page", async () => {
    const answers: boolean[] = [];
    renderAt("/acme/v1-demo-review");
    await screen.findByTestId("v1-demo-review");
    act(() => {
      void confirm(DELETE).then((ok) => answers.push(ok));
    });
    await screen.findByRole("alertdialog");
    act(() => {
      navigate("/acme/v1-demo-review?tab=2");
    });
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    act(() => {
      navigate("/acme/v1-demo-review/details");
    });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(answers).toEqual([false]));
    expect(screen.getByTestId("v1-demo-review")).toBeTruthy();
  });

  it("contains a v1 failure in its own boundary instead of unmounting the app", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const broken = { ...DEMO_PAGES[0], page: "DEMO-BROKEN" } as const;
    renderAt("/acme/v1-demo", {
      registry: { pages: [broken], entries: [broken] },
    });
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
  });

  it.each([
    ["in a handler", async () => undefined],
    ["after a request", () => new Promise((done) => setTimeout(done, 10))],
  ])("shows a confirm asked in the same tick as a move on the page, %s", async (_when, before) => {
    const answers: boolean[] = [];
    renderAt("/acme/v1-demo-review");
    await screen.findByTestId("v1-demo-review");
    await act(async () => {
      await before();
      navigate("/acme/v1-demo-review/details");
      void confirm(DELETE).then((ok) => answers.push(ok));
    });
    expect(await screen.findByRole("alertdialog")).toBeTruthy();
    expect(where()).toBe("/acme/v1-demo-review/details");
    expect(answers).toEqual([]);
    // It belongs to the new path, so leaving that closes it.
    act(() => {
      navigate("/acme/v1-demo-review");
    });
    await waitFor(() => expect(answers).toEqual([false]));
  });

  it("shows a confirm asked in the same tick as a move to another page", async () => {
    const answers: boolean[] = [];
    renderAt("/acme/v1-demo-review");
    // Loads its chunk: a page still loading has no host to show the confirm.
    await screen.findByTestId("v1-demo-review");
    act(() => navigate("/acme/v1-demo"));
    await screen.findByTestId("v1-demo");
    act(() => {
      navigate("/acme/v1-demo-review");
      void confirm(DELETE).then((ok) => answers.push(ok));
    });
    expect(await screen.findByRole("alertdialog")).toBeTruthy();
    await act(() => new Promise((done) => setTimeout(done, 5)));
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    expect(screen.getByTestId("v1-demo-review")).toBeTruthy();
    expect(answers).toEqual([]);
  });

  it("never renders an open confirm's content on a new path of its page", async () => {
    const paths: string[] = [];
    function QueueOnly() {
      paths.push(useLocation().pathname);
      return null;
    }
    renderAt("/acme/v1-demo-review");
    const page = await screen.findByTestId("v1-demo-review");
    act(() => void confirm({ ...DELETE, details: <QueueOnly /> }));
    await screen.findByRole("alertdialog");
    act(() => {
      navigate("/acme/v1-demo-review/details");
    });
    expect([...new Set(paths)]).toEqual(["/acme/v1-demo-review"]);
    expect(screen.getByTestId("v1-demo-review")).toBe(page);
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it.each([
    ["subscription", true],
    ["client", false],
  ] as const)("shows a late %s failure as a toast, persistent: %s", async (kind, persistent) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const user = userEvent.setup();
    let fail: (error: Error) => void = () => undefined;
    const action = () =>
      new Promise<void>((_, reject) => {
        fail = reject;
      });
    renderAt("/acme/v1-demo-review");
    await screen.findByTestId("v1-demo-review");
    act(() => void confirm({ ...DELETE, action }));
    const dialog = await screen.findByRole("alertdialog");
    vi.setSystemTime(Date.now() + 60_000);
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    act(() => {
      navigate("/acme/v1-demo-review/details");
    });
    const show = vi.fn(() => "toast");
    const restore = setNotifier({ show, dismiss: () => undefined });
    await act(async () =>
      fail(new ApiError({ kind, message: "Not deleted." })),
    );
    restore();
    expect(show).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Not deleted.", persistent }),
    );
    vi.useRealTimers();
  });

  it("clears a v1 failure when the user moves to another URL of the same page", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const flaky = { ...DEMO_PAGES[1], page: "DEMO-FLAKY" } as const;
    renderAt("/acme/v1-demo-review/details", {
      registry: { pages: [flaky], entries: [flaky] },
    });
    expect(await screen.findByRole("alert")).toBeTruthy();

    act(() => {
      navigate("/acme/v1-demo-review");
    });
    expect(await screen.findByTestId("v1-flaky")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("reloads once on a stale v1 chunk, and shows the fallback if it fails again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const reload = vi
      .spyOn(window.location, "reload")
      .mockImplementation(() => undefined);
    const gone = { ...DEMO_PAGES[0], page: "DEMO-CHUNK" } as const;
    const registry = { pages: [gone], entries: [gone] };

    const first = renderAt("/acme/v1-demo", { registry });
    await screen.findByRole("alert");
    expect(reload).toHaveBeenCalledTimes(1);

    // The reloaded page fails again within ten seconds: no second reload.
    first.unmount();
    renderAt("/acme/v1-demo", { registry });
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

describe("VersionSwitch between two v1 pages", () => {
  const rail = () => screen.getByRole("navigation", { name: "Main" });

  /** A test-only page at `/:orgName/<path>`, otherwise like the demo page. */
  const page = (key: `DEMO-${string}`, path: string) =>
    ({
      ...DEMO_PAGES[0],
      page: key,
      v1Routes: [`/:orgName/${path}`],
      replaces: [],
      toV0: {},
      toV1: {},
    }) as const;

  it("keeps the same rail element when moving between two v1 pages", async () => {
    const user = userEvent.setup();
    renderAt("/acme/v1-demo-review");
    await screen.findByTestId("v1-demo-review");
    const before = rail();
    await user.click(
      screen.getByRole("link", { name: "Back to v1 demo page" }),
    );
    expect(await screen.findByTestId("v1-demo")).toBeTruthy();
    expect(where()).toBe("/acme/v1-demo");
    expect(rail()).toBe(before);
  });

  it("gives the second page a fresh component", async () => {
    const user = userEvent.setup();
    const a = page("DEMO-COUNT-A", "count-a");
    const b = page("DEMO-COUNT-B", "count-b");
    renderAt("/acme/count-a", { registry: { pages: [a, b], entries: [a, b] } });
    await user.click(await screen.findByRole("button", { name: "a count 0" }));
    expect(screen.getByRole("button", { name: "a count 1" })).toBeTruthy();
    const before = rail();

    act(() => {
      navigate("/acme/count-b");
    });
    expect(
      await screen.findByRole("button", { name: "b count 0" }),
    ).toBeTruthy();
    expect(rail()).toBe(before);
  });

  it("while the next page's chunk loads, shows the loading state under the previous page's bars, keeping the rail", async () => {
    const first = page("DEMO-TITLED", "first");
    const second = page("DEMO-PENDING", "second");
    renderAt("/acme/first", {
      registry: { pages: [first, second], entries: [first, second] },
    });
    await screen.findByTestId("First page");
    const contextBar = () =>
      document.querySelector('[data-slot="context-bar-slot"]');
    const tabBar = () => document.querySelector('[data-slot="tab-bar-slot"]');
    expect(contextBar()).toHaveTextContent("First page");
    expect(tabBar()).toHaveTextContent("First page tab");
    const before = rail();

    // A real router navigation, not a remount.
    act(() => {
      navigate("/acme/second");
    });
    expect(where()).toBe("/acme/second");
    // React hides the old page's own elements (display: none) and main shows
    // the page's loading state. The old page's bars are portals, which React
    // does not hide, so its title and tabs stay in the bars until the new
    // page mounts its own.
    expect(screen.getByTestId("First page")).not.toBeVisible();
    expect(
      screen.getByRole("heading", { level: 1, name: "First page" }),
    ).toBeVisible();
    expect(screen.getByRole("tab", { name: "First page tab" })).toBeVisible();
    expect(
      screen.getByRole("main").querySelector('[data-slot="skeleton-text"]'),
    ).toBeVisible();
    expect(rail()).toBe(before);

    await act(async () => {
      pendingChunk.release();
    });
    expect(await screen.findByTestId("Second page")).toBeTruthy();
    expect(screen.queryByTestId("First page")).toBeNull();
    expect(contextBar()).toHaveTextContent("Second page");
    expect(contextBar()).not.toHaveTextContent("First page");
    expect(tabBar()).toHaveTextContent("Second page tab");
    expect(tabBar()).not.toHaveTextContent("First page");
    expect(
      screen.getByRole("main").querySelector('[data-slot="skeleton-text"]'),
    ).toBeNull();
    expect(rail()).toBe(before);
  });

  it("clears a failure outside the page when the user moves to another page", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    // No component: V1App itself throws, above the page's own boundary.
    const broken = page("DEMO-BROKEN", "broken");
    const registry = {
      pages: [broken, DEMO_PAGES[0]],
      entries: [broken, DEMO_PAGES[0]],
    };
    renderAt("/acme/broken", { registry });
    expect(await screen.findByRole("alert")).toBeTruthy();

    act(() => {
      navigate("/acme/v1-demo");
    });
    expect(await screen.findByTestId("v1-demo")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("clears a page's failure when the user moves to another page, keeping the shell", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const flaky = { ...DEMO_PAGES[1], page: "DEMO-FLAKY" } as const;
    const registry = {
      pages: [flaky, DEMO_PAGES[0]],
      entries: [flaky, DEMO_PAGES[0]],
    };
    renderAt("/acme/v1-demo-review/details", { registry });
    const alert = await screen.findByRole("alert");
    expect(screen.getByRole("main")).toContainElement(alert);
    const before = rail();

    act(() => {
      navigate("/acme/v1-demo");
    });
    expect(await screen.findByTestId("v1-demo")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(rail()).toBe(before);
  });
});
