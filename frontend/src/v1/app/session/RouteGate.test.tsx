import type { QueryClient } from "@tanstack/react-query";
import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { RouteAccess } from "@v1/app/registry/types";
import {
  buildRegistry,
  makeSlot,
  type PluginManifest,
  PluginProvider,
} from "@v1/lib/plugins";
import { useSession } from "@v1/lib/session";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { currentOrganizationId } from "@v1/services/context";
import type { SearchResponse } from "@v1/services/globalSearch";
import { sessionKeys } from "@v1/services/session";
import {
  DOCUMENT_STUDIO,
  LLM_WHISPERER,
  type ShellProduct,
  SIDEBAR_ICON_BUTTON_CLASS,
} from "@v1/shell";
import { UNAVAILABLE_HINT } from "@v1/shell/search/GlobalSearchPanel";
import { useOldVersionStore } from "@v1/stores/oldVersion";
import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  makeSession,
  mockApi,
  renderV1,
  toV1Session,
} from "@v1/test";
import {
  guestHandlers,
  organizationRow,
  sessionHandlers,
} from "@v1/test/fixtures/session";
import type { ReactNode } from "react";
import { Link, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RouteGate } from "./RouteGate";

const identify = vi.hoisted(() => vi.fn());
vi.mock("@v1/lib/analytics", () => ({ identifyUser: identify }));
const topBar = vi.hoisted(() => ({ throws: false }));
vi.mock("@v1/shell/TopBar", async (actual) => {
  const real = await actual<typeof import("@v1/shell/TopBar")>();
  return {
    ...real,
    TopBar: (props: Parameters<typeof real.TopBar>[0]) => {
      if (topBar.throws) {
        throw new Error("top bar bug");
      }
      return real.TopBar(props);
    },
  };
});
// Off by default: the real registry declares no Document Studio page yet, so
// it resolves nothing these tests search for. On, it fills the route's pattern with the params it is given, to
// show the shell passes the registry's resolver and the result's params.
const resolver = vi.hoisted(() => ({ resolvesAll: false }));
vi.mock("@v1/app/api", async (actual) => {
  const real = await actual<typeof import("@v1/app/api")>();
  return {
    ...real,
    resolveUrl: (...args: Parameters<typeof real.resolveUrl>) => {
      const [, pattern, params] = args;
      return resolver.resolvesAll
        ? pattern.replace(
            /:(\w+)/g,
            (slot, name: string) => params[name] ?? slot,
          )
        : real.resolveUrl(...args);
    },
  };
});
const signOutAndLeave = vi.hoisted(() => vi.fn<() => Promise<void>>());
vi.mock("@v1/services/session", async (actual) => ({
  ...(await actual<typeof import("@v1/services/session")>()),
  signOutAndLeave,
}));

const ORG_ID = DEFAULT_SESSION.organization.id;
const ORG = DEFAULT_SESSION.organization.urlName;
const member = makeSession({ role: "user" });
const DENIED = "You don't have access to this page";

type Slots = PluginManifest["slots"];

/** A provider whose cloud gates are `slots`; `report` records plugin failures. */
function gates(slots: Slots, report = vi.fn()) {
  const manifest: PluginManifest = {
    id: "gates",
    distributions: ["cloud"],
    slots,
  };
  const slot = makeSlot(buildRegistry([manifest], "cloud"), report);
  return (ui: ReactNode) => <PluginProvider slot={slot}>{ui}</PluginProvider>;
}

const passThrough = (label: string) => async () => ({
  default: ({ children }: { children: ReactNode }) => (
    <section>
      {label}: {children}
    </section>
  ),
});

function Broken(): never {
  throw new Error("page bug");
}

function Page() {
  const { user, organization } = useSession();
  return (
    <p>
      page for {user.name} in {organization.displayName}
    </p>
  );
}

/** Where a redirect landed, and the state it carried. */
function Where() {
  const { pathname, search, state } = useLocation();
  return (
    <output data-testid="where" data-state={JSON.stringify(state)}>
      {pathname}
      {search}
    </output>
  );
}

function renderGate(
  access: RouteAccess,
  {
    route = `/${ORG}/page`,
    wrap = (ui: ReactNode) => ui,
    page = access === "guest" ? <p>guest page</p> : <Page />,
    shell = null,
  }: {
    route?: string;
    wrap?: (ui: ReactNode) => ReactNode;
    page?: ReactNode;
    shell?: ShellProduct | null;
  } = {},
) {
  const gate = (
    <RouteGate access={access} shell={shell}>
      {page}
    </RouteGate>
  );
  const ui = (
    <Routes>
      <Route path="/:orgName/page" element={gate} />
      <Route path="/:orgName/other" element={gate} />
      <Route path="/sign-in-page" element={gate} />
      <Route path="/no-org-page" element={gate} />
      <Route path="*" element={<Where />} />
    </Routes>
  );
  // No session from the harness: the gate loads its own.
  return renderV1(
    wrap(
      <>
        {ui}
        <Link to={`/${ORG}/other`}>Go elsewhere</Link>
      </>,
    ),
    { route, session: null },
  );
}

/** The shell's landmarks: its top bar, its rail and its main. */
const shellParts = () => ({
  banner: screen.queryByRole("banner"),
  rail: screen.queryByRole("navigation", { name: "Main" }),
  main: screen.queryByRole("main"),
});

const landed = async () => {
  const where = await screen.findByTestId("where");
  return {
    at: where.textContent,
    state: JSON.parse(where.dataset.state ?? "null"),
  };
};

/** The v1 error boundary's fallback, which has no InlineAlert (GATE_FAILED does). */
const boundaryFallback = async () => {
  const text = await screen.findByText("This page could not be loaded.");
  expect(text.closest("[data-slot='inline-alert']")).toBeNull();
  return text;
};

beforeEach(() => {
  topBar.throws = false;
  useOldVersionStore.setState({ userId: null, oldVersion: null, chosen: {} });
  signOutAndLeave.mockReset().mockResolvedValue();
});

describe("RouteGate", () => {
  it("sends a guest to sign in, remembering the URL", async () => {
    mockApi(...guestHandlers());
    renderGate("authenticated");
    const { at, state } = await landed();
    expect(at).toBe("/landing");
    expect(state.from.pathname).toBe(`/${ORG}/page`);
  });

  it("renders the page for a member, with the session, organisation and user applied", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated");
    expect(
      await screen.findByText("page for Ada in Example Org"),
    ).toBeInTheDocument();
    expect(currentOrganizationId()).toBe(ORG_ID);
    expect(useOldVersionStore.getState().userId).toBe(member.user.id);
    expect(identify).toHaveBeenCalledWith(toV1Session(member));
  });

  it("checks the URL against the organisation's URL name, not its id", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { route: `/${ORG_ID}/page` });
    expect((await landed()).at).toBe("/landing");
  });

  it("shows the no-permission state to a member on an admin page", async () => {
    mockApi(...sessionHandlers(member));
    const { container } = renderGate("admin");
    expect(
      await screen.findByRole("heading", { name: DENIED }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/page for/)).not.toBeInTheDocument();
    await expect(container).toHaveNoA11yViolations();
  });

  it("renders an admin page for an admin", async () => {
    mockApi(...sessionHandlers(DEFAULT_SESSION));
    renderGate("admin");
    expect(await screen.findByText(/page for Ada/)).toBeInTheDocument();
  });

  it("denies a platform-admin page when no cloud gate decides it", async () => {
    mockApi(...sessionHandlers(DEFAULT_SESSION));
    renderGate("platform-admin");
    expect(
      await screen.findByRole("heading", { name: DENIED }),
    ).toBeInTheDocument();
  });

  it("sends a URL naming another organisation to sign-in, which opens the current one", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { route: "/someone-else/page" });
    const { at, state } = await landed();
    expect(at).toBe("/landing");
    expect(state).toBeNull();
  });

  it("sends a user with several organisations and none current to selection", async () => {
    const organizations = [
      organizationRow(member),
      organizationRow(
        makeSession({ organization: { id: "org-2", urlName: "other" } }),
      ),
    ];
    mockApi(...sessionHandlers(member, { current: null, organizations }));
    renderGate("authenticated");
    const { at, state } = await landed();
    expect(at).toBe("/setOrg");
    expect(state).toEqual(organizations);
  });

  it("sends an ended session (412) to v0's error page with its cause, by a full load", async () => {
    const replace = vi
      .spyOn(window.location, "replace")
      .mockImplementation(() => undefined);
    mockApi(
      http.get("/api/v1/organization", () =>
        HttpResponse.json({ code: "USR", domain: "acme.com" }, { status: 412 }),
      ),
      ...sessionHandlers(member),
    );
    renderGate("authenticated");
    await vi.waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/error?code=USR&domain=acme.com"),
    );
  });

  it.each([
    [
      "the session's organisation is gone and several remain",
      { current: "gone" },
      "You no longer have access to this organisation.",
    ],
    [
      "the user belongs to no organisation",
      { organizations: [] },
      "Your account does not belong to any organisation.",
    ],
  ])("offers sign-out when %s", async (_, options, message) => {
    const organizations = [
      organizationRow(member),
      organizationRow(
        makeSession({ organization: { id: "org-2", urlName: "other" } }),
      ),
    ];
    mockApi(...sessionHandlers(member, { organizations, ...options }));
    renderGate("authenticated");
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.getByTestId(STATE_TEST_IDS.error)).toHaveTextContent(message);
    expect(screen.queryByTestId("where")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(signOutAndLeave).toHaveBeenCalledTimes(1);
    // Gone after one click, so a second sign-out cannot race the first.
    expect(
      screen.queryByRole("button", { name: "Sign out" }),
    ).not.toBeInTheDocument();
  });

  it("offers sign-out when the organisation list answers 403", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    mockApi(
      http.get("/api/v1/organization", () =>
        HttpResponse.json(
          {},
          { status: 403, headers: { "X-Request-ID": "req-list" } },
        ),
      ),
      ...sessionHandlers(member),
    );
    renderGate("authenticated");
    expect(
      await screen.findByRole("button", { name: "Sign out" }),
    ).toBeInTheDocument();
    // Support needs the refused request's id.
    expect(screen.getByTestId(STATE_TEST_IDS.error)).toHaveTextContent(
      "Request ID req-list",
    );
    expect(screen.queryByTestId(STATE_TEST_IDS.noPermission)).toBeNull();
  });

  it("renders a guest page for a guest, and sends a signed-in user into the app", async () => {
    mockApi(...guestHandlers());
    const { unmount } = renderGate("guest", { route: "/sign-in-page" });
    expect(await screen.findByText("guest page")).toBeInTheDocument();
    unmount();
    mockApi(...sessionHandlers(member));
    renderGate("guest", { route: "/sign-in-page" });
    expect((await landed()).at).toBe("/landing");
  });

  describe("when another tab may have switched the organisation", () => {
    const CHANGED = "Your organisation was changed in another tab.";

    /** Waits until no request is in flight, so every reply is applied. */
    const settled = (client: QueryClient) =>
      vi.waitFor(() => expect(client.isFetching()).toBe(0));

    /** The page at `route` and its check on opening, then focus with the session answered by `handlers`. */
    async function refocus(
      route: string,
      handlers: Parameters<typeof mockApi>,
    ) {
      mockApi(...sessionHandlers(member));
      const { queryClient } = renderGate("authenticated", { route });
      await screen.findByText(/page for Ada/);
      await settled(queryClient);
      mockApi(...handlers);
      fireEvent.focus(window);
      return queryClient;
    }

    it("closes a page with no organisation in its URL, and offers a reload", async () => {
      await refocus(
        "/no-org-page",
        sessionHandlers(member, { current: "org-2" }),
      );
      expect(await screen.findByTestId(STATE_TEST_IDS.error)).toHaveTextContent(
        CHANGED,
      );
      expect(
        screen.getByRole("button", { name: "Reload" }),
      ).toBeInTheDocument();
      expect(screen.queryByText(/page for Ada/)).toBeNull();
    });

    it("keeps that page closed after the session switches back", async () => {
      const client = await refocus(
        "/no-org-page",
        sessionHandlers(member, { current: "org-2" }),
      );
      expect(await screen.findByTestId(STATE_TEST_IDS.error)).toHaveTextContent(
        CHANGED,
      );
      mockApi(...sessionHandlers(member));
      fireEvent.focus(window);
      await vi.waitFor(() =>
        expect(client.getQueryData(sessionKeys.organization())).toBe(ORG_ID),
      );
      expect(screen.getByTestId(STATE_TEST_IDS.error)).toHaveTextContent(
        CHANGED,
      );
      expect(screen.queryByText(/page for Ada/)).toBeNull();
    });

    it("covers that page while the check fails, keeping what was typed, until Retry confirms it", async () => {
      vi.spyOn(console, "warn").mockImplementation(() => undefined);
      const user = userEvent.setup();
      mockApi(...sessionHandlers(member));
      const page = (
        <>
          <Page />
          <input aria-label="Note" />
        </>
      );
      const { queryClient } = renderGate("authenticated", {
        route: "/no-org-page",
        page,
      });
      await user.type(
        await screen.findByRole("textbox", { name: "Note" }),
        "half typed",
      );
      await settled(queryClient);
      mockApi(
        http.get("/api/v1/session", () =>
          HttpResponse.json({}, { status: 500 }),
        ),
      );
      fireEvent.focus(window);
      const dialog = await screen.findByRole("alertdialog", {
        name: "Could not confirm your organisation.",
      });
      mockApi(...sessionHandlers(member));
      await user.click(within(dialog).getByRole("button", { name: "Retry" }));
      await vi.waitFor(() =>
        expect(screen.queryByRole("alertdialog")).toBeNull(),
      );
      expect(screen.getByRole("textbox", { name: "Note" })).toHaveValue(
        "half typed",
      );
    });

    it("checks that page when it opens, after a switch made while on another page", async () => {
      mockApi(...sessionHandlers(member));
      const page = (
        <>
          <Page />
          <Link to="/no-org-page">Open</Link>
        </>
      );
      renderGate("authenticated", { page });
      await screen.findByText(/page for Ada/);
      mockApi(...sessionHandlers(member, { current: "org-2" }));
      await userEvent.click(screen.getByRole("link", { name: "Open" }));
      expect(await screen.findByTestId(STATE_TEST_IDS.error)).toHaveTextContent(
        CHANGED,
      );
    });

    it("keeps that page while the organisation is the same", async () => {
      const seen: string[] = [];
      const client = await refocus(
        "/no-org-page",
        sessionHandlers(member, { seen }),
      );
      await vi.waitFor(() => expect(seen).toEqual(["GET /api/v1/session"]));
      await settled(client);
      expect(screen.getByText(/page for Ada/)).toBeInTheDocument();
    });

    it("keeps that page when the user was signed out", async () => {
      const client = await refocus("/no-org-page", guestHandlers());
      await vi.waitFor(() =>
        expect(client.getQueryData(sessionKeys.organization())).toBeNull(),
      );
      expect(screen.getByText(/page for Ada/)).toBeInTheDocument();
      expect(screen.queryByTestId(STATE_TEST_IDS.error)).toBeNull();
    });

    it("does not check a page whose URL names its organisation", async () => {
      const seen: string[] = [];
      await refocus(
        `/${ORG}/page`,
        sessionHandlers(member, { current: "org-2", seen }),
      );
      // Long enough for the check above to have reached the mock.
      await new Promise((resolve) => setTimeout(resolve, 100));
      expect(seen).toEqual([]);
      expect(screen.getByText(/page for Ada/)).toBeInTheDocument();
    });
  });

  it("renders a public page for a guest, past no cloud gate", async () => {
    mockApi(...guestHandlers());
    const entitlement = vi.fn(passThrough("entitled"));
    renderGate("public", {
      route: "/sign-in-page",
      wrap: gates({ "route.entitlement": entitlement }),
      page: <p>public page</p>,
    });
    expect(await screen.findByText("public page")).toBeInTheDocument();
    expect(screen.queryByText(/entitled:/)).not.toBeInTheDocument();
    expect(entitlement).not.toHaveBeenCalled();
  });

  it("renders a public page for a member inside the entitlement gate, with the session", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("public", {
      wrap: gates({ "route.entitlement": passThrough("entitled") }),
    });
    expect(await screen.findByText(/entitled:/)).toHaveTextContent(
      "entitled: page for Ada in Example Org",
    );
  });

  it.each([
    "authenticated",
    "public",
  ] as const)("sends a user with several organisations and none current to selection, on a %s page", async (access) => {
    const organizations = [
      organizationRow(member),
      organizationRow(
        makeSession({ organization: { id: "org-2", urlName: "other" } }),
      ),
    ];
    mockApi(...sessionHandlers(member, { current: null, organizations }));
    renderGate(access);
    const { at, state } = await landed();
    expect(at).toBe("/setOrg");
    expect(state).toEqual(organizations);
  });

  it.each([
    "authenticated",
    "public",
  ] as const)("offers sign-out to a user in no organisation, on a %s page", async (access) => {
    mockApi(...sessionHandlers(member, { organizations: [] }));
    renderGate(access);
    expect(
      await screen.findByText(
        "Your account does not belong to any organisation.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/page for/)).not.toBeInTheDocument();
    expect(screen.queryByTestId("where")).not.toBeInTheDocument();
  });

  it.each([
    "authenticated",
    "public",
  ] as const)("sends a member on a %s page naming another organisation away", async (access) => {
    mockApi(...sessionHandlers(member));
    renderGate(access, { route: "/someone-else/page" });
    expect((await landed()).at).toBe("/landing");
  });

  it("sends a guest on a public page naming an organisation to sign in", async () => {
    mockApi(...guestHandlers());
    renderGate("public");
    expect((await landed()).at).toBe("/landing");
  });

  it("shows a failed load inline with Retry", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    mockApi(
      http.get("/api/v1/session", () => HttpResponse.json({}, { status: 500 })),
    );
    renderGate("authenticated");
    expect(
      await screen.findByRole("button", { name: "Retry" }),
    ).toBeInTheDocument();
  });

  it("lets a cloud plugin gate every signed-in page, and decide platform-admin pages", async () => {
    mockApi(...sessionHandlers(member));
    const wrap = gates({
      "route.entitlement": passThrough("entitled"),
      "route.platform-admin": passThrough("platform admin"),
    });
    const { unmount } = renderGate("authenticated", { wrap });
    expect(await screen.findByText(/entitled:/)).toHaveTextContent(
      "entitled: page for Ada in Example Org",
    );
    unmount();
    renderGate("platform-admin", { wrap });
    const decided = await screen.findByText(/platform admin:/);
    expect(decided).toHaveTextContent("platform admin: page for Ada");
    expect(decided.parentElement).toHaveTextContent(
      /^entitled: platform admin/,
    );
  });

  it("keeps the page hidden while a gate's plugin loads", async () => {
    mockApi(...sessionHandlers(member));
    let release: () => void = () => undefined;
    const loaded = new Promise<void>((resolve) => {
      release = resolve;
    });
    const gate = passThrough("entitled");
    const started = vi.fn();
    const wrap = gates({
      "route.entitlement": async () => {
        started();
        await loaded;
        return gate();
      },
    });
    renderGate("authenticated", { wrap });
    await vi.waitFor(() => expect(started).toHaveBeenCalled());
    expect(screen.queryByText(/page for/)).not.toBeInTheDocument();
    expect(screen.getByTestId(STATE_TEST_IDS.loading)).toBeInTheDocument();
    release();
    expect(await screen.findByText(/entitled:/)).toBeInTheDocument();
  });

  it("keeps the page closed when a gate's plugin fails to load", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi(...sessionHandlers(member));
    const report = vi.fn();
    const wrap = gates(
      { "route.entitlement": () => Promise.reject(new Error("chunk gone")) },
      report,
    );
    renderGate("authenticated", { wrap });
    expect(
      await screen.findByText("This page could not be loaded."),
    ).toBeInTheDocument();
    expect(screen.getByTestId(STATE_TEST_IDS.error)).toHaveTextContent(
      "This page could not be loaded.",
    );
    expect(screen.queryByText(/page for/)).not.toBeInTheDocument();
    expect(report).toHaveBeenCalledTimes(1);
  });

  it.each([
    "authenticated",
    "platform-admin",
  ] as const)("a %s page that throws is the page's error, not the gate plugin's", async (access) => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi(...sessionHandlers(member));
    const report = vi.fn();
    const wrap = gates(
      {
        "route.entitlement": passThrough("entitled"),
        "route.platform-admin": passThrough("platform admin"),
      },
      report,
    );
    renderGate(access, { wrap, page: <Broken /> });
    expect(
      await screen.findByText("This page could not be loaded."),
    ).toBeInTheDocument();
    expect(screen.getByText(/entitled:/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: DENIED })).toBeNull();
    expect(report).not.toHaveBeenCalled();
  });
});

describe("RouteGate shell", () => {
  it("wraps a signed-in organisation page in the shell", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { shell: DOCUMENT_STUDIO });
    const content = await screen.findByText("page for Ada in Example Org");
    const { banner, rail, main } = shellParts();
    expect(banner).toBeInTheDocument();
    expect(rail).toBeInTheDocument();
    expect(main).toContainElement(content);
  });

  it("puts global search in the top bar, styled for it", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { shell: DOCUMENT_STUDIO });
    await screen.findByText("page for Ada in Example Org");
    const trigger = within(shellParts().banner as HTMLElement).getByRole(
      "button",
      { name: "Search" },
    );
    for (const name of SIDEBAR_ICON_BUTTON_CLASS.split(" ")) {
      expect(trigger).toHaveClass(name);
    }
  });

  // ⌘K on a Mac is the shortcut hook's (shortcut.test.tsx): happy-dom is not
  // an Apple platform, so here Ctrl+K is the modifier shortcut.
  it("mounts search once: one trigger, and Ctrl+K or / opens one panel", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { shell: DOCUMENT_STUDIO });
    await screen.findByText("page for Ada in Example Org");
    expect(screen.getAllByRole("button", { name: "Search" })).toHaveLength(1);
    const palettes = () => screen.queryAllByRole("dialog", { name: "Search" });

    fireEvent.keyDown(document.body, { key: "k", code: "KeyK", ctrlKey: true });
    expect(palettes()).toHaveLength(1);
    await userEvent.keyboard("{Escape}");
    expect(palettes()).toHaveLength(0);

    fireEvent.keyDown(document.body, { key: "/" });
    expect(palettes()).toHaveLength(1);
  });

  it("does not open search over an open menu", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { shell: DOCUMENT_STUDIO });
    await screen.findByText("page for Ada in Example Org");
    await userEvent.click(screen.getByRole("button", { name: "Account menu" }));
    await screen.findByRole("menu");

    fireEvent.keyDown(document.body, { key: "/" });
    fireEvent.keyDown(document.body, { key: "k", code: "KeyK", ctrlKey: true });
    expect(screen.queryByRole("dialog", { name: "Search" })).toBeNull();
  });

  const searchAnswer: SearchResponse = {
    query: "inv",
    groups: [
      {
        type: "workflow",
        label: "Workflows",
        has_more: false,
        results: [
          {
            type: "workflow",
            id: "w1",
            name: "Invoice to ERP sync",
            context: null,
            match: "name",
            route: { key: "workflow.detail", params: { id: "w1" } },
          },
        ],
      },
    ],
    failed_types: [],
  };
  async function searchInShell() {
    mockApi(
      ...sessionHandlers(member),
      http.get(`*${apiPath(member, "/search/")}`, () =>
        HttpResponse.json(searchAnswer),
      ),
    );
    renderGate("authenticated", { shell: DOCUMENT_STUDIO });
    await screen.findByText("page for Ada in Example Org");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    await userEvent.keyboard("inv");
    return screen.findByRole("option", { name: /Invoice to ERP sync/ });
  }

  // Flips once PAGES (app/registry/entries.ts) declares a page whose v1
  // routes include the result's pattern, `/:orgName/workflows/:id`.
  it("greys out a result while no v1 page or route can open it", async () => {
    const row = await searchInShell();
    expect(row).toHaveAttribute("aria-disabled", "true");
    expect(row).toHaveTextContent(UNAVAILABLE_HINT);
  });

  it("opens results through the registry's resolver", async () => {
    resolver.resolvesAll = true;
    try {
      const row = await searchInShell();
      expect(row).not.toHaveAttribute("aria-disabled", "true");
      await userEvent.click(row);
      expect(await screen.findByTestId("where")).toHaveTextContent(
        `/${ORG}/workflows/w1`,
      );
    } finally {
      resolver.resolvesAll = false;
    }
  });

  it("frames a signed-in page in the shell of the product it is given", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { shell: LLM_WHISPERER });
    await screen.findByText("page for Ada in Example Org");
    const { banner } = shellParts();
    expect(banner).toHaveTextContent("LLMWhisperer");
    expect(banner).not.toHaveTextContent("Document Studio");
  });

  // Until the portal has a search source, LLMWhisperer has no search at all.
  it("gives the LLMWhisperer shell no search: no trigger, no shortcut, no /search/ request", async () => {
    const searched = vi.fn();
    mockApi(
      ...sessionHandlers(member),
      http.get(/\/search\//, ({ request }) => {
        searched(request.url);
        return HttpResponse.json(searchAnswer);
      }),
    );
    renderGate("authenticated", { shell: LLM_WHISPERER });
    await screen.findByText("page for Ada in Example Org");
    expect(screen.queryByRole("button", { name: "Search" })).toBeNull();

    fireEvent.keyDown(document.body, { key: "k", code: "KeyK", ctrlKey: true });
    fireEvent.keyDown(document.body, { key: "k", code: "KeyK", metaKey: true });
    fireEvent.keyDown(document.body, { key: "/" });
    await userEvent.keyboard("inv");
    expect(screen.queryByRole("dialog", { name: "Search" })).toBeNull();
    expect(searched).not.toHaveBeenCalled();
  });

  it("renders a signed-in page with no shell when given none", async () => {
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { shell: null });
    await screen.findByText("page for Ada in Example Org");
    expect(shellParts()).toEqual({ banner: null, rail: null, main: null });
  });

  it("renders a guest page with no shell", async () => {
    mockApi(...guestHandlers());
    renderGate("guest", { route: "/sign-in-page", shell: DOCUMENT_STUDIO });
    await screen.findByText("guest page");
    expect(shellParts()).toEqual({ banner: null, rail: null, main: null });
  });

  it("shows the entitlement gate's screen without the shell", async () => {
    mockApi(...sessionHandlers(member));
    // A filler that withholds the page, as cloud's does when a trial ends.
    const wrap = gates({
      "route.entitlement": async () => ({
        default: () => <p>Your trial has ended</p>,
      }),
    });
    renderGate("authenticated", { wrap, shell: DOCUMENT_STUDIO });
    expect(await screen.findByText("Your trial has ended")).toBeInTheDocument();
    expect(shellParts()).toEqual({ banner: null, rail: null, main: null });
    expect(screen.queryByText(/page for/)).not.toBeInTheDocument();
  });

  it("keeps a shell error the shell's, not the gate plugin's, and clears it on navigation", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi(...sessionHandlers(member));
    const report = vi.fn();
    const wrap = gates(
      { "route.entitlement": passThrough("entitled") },
      report,
    );
    topBar.throws = true;
    const { user } = renderGate("authenticated", {
      wrap,
      shell: DOCUMENT_STUDIO,
    });
    const fallback = await boundaryFallback();
    expect(screen.getByText(/entitled:/)).toContainElement(fallback);
    expect(report).not.toHaveBeenCalled();

    topBar.throws = false;
    await user.click(screen.getByRole("link", { name: "Go elsewhere" }));
    const content = await screen.findByText("page for Ada in Example Org");
    expect(shellParts().main).toContainElement(content);
    expect(shellParts().banner).toBeInTheDocument();
    expect(
      screen.queryByText("This page could not be loaded."),
    ).not.toBeInTheDocument();
  });

  it("keeps a page error in a gated shell inside main, with the rail and top bar standing", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi(...sessionHandlers(member));
    const report = vi.fn();
    const wrap = gates(
      { "route.entitlement": passThrough("entitled") },
      report,
    );
    renderGate("authenticated", {
      wrap,
      shell: DOCUMENT_STUDIO,
      page: <Broken />,
    });
    const fallback = await boundaryFallback();
    const { banner, rail, main } = shellParts();
    expect(main).toContainElement(fallback);
    expect(banner).toBeInTheDocument();
    expect(rail).toBeInTheDocument();
    expect(report).not.toHaveBeenCalled();
  });

  it("keeps a page error inside the shell, with the rail still there", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi(...sessionHandlers(member));
    renderGate("authenticated", { shell: DOCUMENT_STUDIO, page: <Broken /> });
    const alert = await screen.findByText("This page could not be loaded.");
    expect(shellParts().main).toContainElement(alert);
    expect(shellParts().rail).toBeInTheDocument();
  });
});
