import { screen, within } from "@testing-library/react";
import { Button } from "@v1/components/ui/button";
import { useRailStore } from "@v1/stores/rail";
import { makeSession, mockMatchMedia, renderV1 } from "@v1/test";
import { LayoutGrid } from "lucide-react";
import { StrictMode, useState } from "react";
import { Link } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "./AppShell";
import { ContextBar, TabBar } from "./bars";
import { API_HUB, DOCUMENT_STUDIO, LLM_WHISPERER } from "./destinations";
import { UnsupportedWidth } from "./UnsupportedWidth";

const TABS = [
  { value: "parser", label: "Document Parser" },
  { value: "combined", label: "Combined Output" },
] as const;

/** A page with a context bar and, optionally, a tab bar. */
function Page({ tabs = false }: Readonly<{ tabs?: boolean }>) {
  const [tab, setTab] = useState("parser");
  return (
    <>
      <ContextBar
        title="Sample Credit Card Parser Automation"
        back={{ to: "/acme/tools", label: "Back to Prompt Studio" }}
        subtitle={<span>6 prompts</span>}
        actions={<Button>Deploy as API</Button>}
      />
      {tabs && (
        <TabBar
          label="Project views"
          tabs={TABS}
          value={tab}
          onValueChange={setTab}
        />
      )}
      <p>Page content for {tab}</p>
    </>
  );
}

function Shell({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <AppShell
      product={DOCUMENT_STUDIO}
      resolveUrl={() => null}
      pluginDestinations={[]}
    >
      {children}
    </AppShell>
  );
}

const contextSlot = (container: HTMLElement) =>
  container.querySelector<HTMLElement>('[data-slot="context-bar-slot"]');
const tabSlot = (container: HTMLElement) =>
  container.querySelector<HTMLElement>('[data-slot="tab-bar-slot"]');

beforeEach(() => {
  // happy-dom's window is 1024 wide, which would collapse the rail as narrow.
  mockMatchMedia();
  useRailStore.setState({
    stored: "expanded",
    state: "expanded",
    narrow: false,
    touched: false,
  });
});

describe("AppShell", () => {
  it("hands its search and notification controls to the top bar", () => {
    renderV1(
      <AppShell
        product={DOCUMENT_STUDIO}
        resolveUrl={() => null}
        pluginDestinations={[]}
        search={<Button>Search</Button>}
        notifications={<Button>Notifications</Button>}
      >
        <p>Page</p>
      </AppShell>,
      { route: "/acme/tools" },
    );
    const banner = screen.getByRole("banner");
    for (const name of ["Search", "Notifications"]) {
      expect(within(banner).getByRole("button", { name })).toBeInTheDocument();
    }
  });

  it("renders a page's context bar inside the shell's bar, above the content", () => {
    const { container } = renderV1(
      <Shell>
        <Page />
      </Shell>,
      { route: "/acme/tools/1" },
    );
    const slot = contextSlot(container);
    const heading = screen.getByRole("heading", {
      level: 1,
      name: "Sample Credit Card Parser Automation",
    });
    expect(slot).toContainElement(heading);
    expect(heading).toHaveClass("ui:text-body", "ui:font-semibold");
    const back = screen.getByRole("link", { name: "Back to Prompt Studio" });
    expect(back).toHaveAttribute("href", "/acme/tools");
    expect(slot).toContainElement(back);
    expect(slot).toContainElement(
      screen.getByRole("button", { name: "Deploy as API" }),
    );
    const main = screen.getByRole("main");
    expect(main).not.toContainElement(heading);
    expect(main).toHaveTextContent("Page content for parser");
    expect(slot?.compareDocumentPosition(main)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("draws the shell's own text, hover and rules on the sidebar surfaces with the sidebar tokens", () => {
    // The page tokens pass in Light and Dark only because the sidebar there
    // matches the page; on the Unstract theme's navy they fail contrast.
    const { container } = renderV1(
      <Shell>
        <Page tabs />
      </Shell>,
      { route: "/acme/tools/1" },
    );
    expect(screen.getByText("Document Studio")).toHaveClass(
      "ui:text-sidebar-foreground",
    );
    expect(screen.getByRole("heading", { level: 1 })).toHaveClass(
      "ui:text-sidebar-foreground",
    );
    expect(screen.getByText("BUILD")).toHaveClass(
      "ui:text-sidebar-muted-foreground",
    );
    // Plain subtitle text takes its colour from the wrapper.
    expect(screen.getByText("6 prompts").parentElement).toHaveClass(
      "ui:text-sidebar-muted-foreground",
    );
    expect(screen.getByRole("link", { name: "Workflows" })).toHaveClass(
      "ui:text-sidebar-foreground",
      "ui:hover:bg-sidebar-accent",
    );
    expect(
      screen.getByRole("button", { name: "Collapse sidebar" }),
    ).toHaveClass(
      "ui:text-sidebar-muted-foreground",
      "ui:not-disabled:hover:bg-sidebar-accent",
    );
    for (const tab of screen.getAllByRole("tab")) {
      expect(tab).toHaveClass(
        "ui:text-sidebar-muted-foreground",
        "ui:data-[state=active]:text-sidebar-foreground",
      );
    }
    for (const surface of container.querySelectorAll(".ui\\:bg-sidebar")) {
      expect(surface.className).not.toMatch(/ui:border-border\b/);
    }
  });

  it("is two-bar until a page mounts a TabBar, then three-bar", async () => {
    const { container, rerender, user } = renderV1(
      <Shell>
        <Page />
      </Shell>,
    );
    const slot = tabSlot(container);
    // The tab slot has no box of its own: with nothing in it, it takes no height.
    expect(slot).toBeEmptyDOMElement();
    expect(slot?.className ?? "").not.toMatch(
      /ui:(min-)?h-|ui:p[xytb]?-|border/,
    );
    expect(contextSlot(container)).toHaveClass("ui:h-13");

    rerender(
      <Shell>
        <Page tabs />
      </Shell>,
    );
    const tablist = screen.getByRole("tablist", { name: "Project views" });
    expect(slot).toContainElement(tablist);
    expect(slot?.firstElementChild).toHaveClass("ui:h-11", "ui:px-8");
    const parser = screen.getByRole("tab", { name: "Document Parser" });
    expect(parser).toHaveAttribute("aria-selected", "true");
    // The panels are the page's content in main: no tab claims to control one.
    for (const tab of screen.getAllByRole("tab")) {
      expect(tab).not.toHaveAttribute("aria-controls");
    }
    await user.click(screen.getByRole("tab", { name: "Combined Output" }));
    expect(screen.getByRole("main")).toHaveTextContent(
      "Page content for combined",
    );
  });

  it("empties both bars when the page unmounts", () => {
    const { container, rerender } = renderV1(
      <Shell>
        <Page tabs />
      </Shell>,
    );
    expect(contextSlot(container)).toHaveTextContent(
      "Sample Credit Card Parser Automation",
    );
    rerender(
      <Shell>
        <p>Another page</p>
      </Shell>,
    );
    expect(
      screen.queryByText("Sample Credit Card Parser Automation"),
    ).not.toBeInTheDocument();
    expect(contextSlot(container)).toBeEmptyDOMElement();
    expect(tabSlot(container)).toBeEmptyDOMElement();
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
  });

  it("shows only the next page's title when one page replaces another", () => {
    const { container, rerender } = renderV1(
      <Shell>
        <ContextBar key="a" title="Page A" />
      </Shell>,
    );
    expect(contextSlot(container)).toHaveTextContent("Page A");
    rerender(
      <Shell>
        <ContextBar key="b" title="Page B" />
      </Shell>,
    );
    const headings = within(contextSlot(container) as HTMLElement).getAllByRole(
      "heading",
    );
    expect(headings.map((h) => h.textContent)).toEqual(["Page B"]);
    expect(screen.queryByText("Page A")).not.toBeInTheDocument();
  });

  it("shows only the last mounted context bar, and the one before when it unmounts", () => {
    const view = (second: boolean) => (
      <Shell>
        <ContextBar title="Outer" />
        {second && <ContextBar title="Inner" />}
      </Shell>
    );
    const { container, rerender } = renderV1(view(true));
    const titles = () =>
      within(contextSlot(container) as HTMLElement)
        .queryAllByRole("heading", { level: 1 })
        .map((h) => h.textContent);
    expect(titles()).toEqual(["Inner"]);
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    rerender(view(false));
    expect(titles()).toEqual(["Outer"]);
    rerender(view(true));
    expect(titles()).toEqual(["Inner"]);
  });

  it("shows only the last mounted tab bar, and the slot empties with the last one", () => {
    const view = (first: boolean, second: boolean) => (
      <Shell>
        {first && (
          <TabBar
            label="First"
            tabs={TABS}
            value="parser"
            onValueChange={vi.fn()}
          />
        )}
        {second && (
          <TabBar
            label="Second"
            tabs={TABS}
            value="parser"
            onValueChange={vi.fn()}
          />
        )}
      </Shell>
    );
    const { container, rerender } = renderV1(view(true, true));
    const slot = tabSlot(container);
    expect(slot?.childElementCount).toBe(1);
    expect(
      screen.getAllByRole("tablist").map((t) => t.getAttribute("aria-label")),
    ).toEqual(["Second"]);
    rerender(view(true, false));
    expect(slot?.childElementCount).toBe(1);
    expect(within(slot as HTMLElement).getByRole("tablist")).toHaveAttribute(
      "aria-label",
      "First",
    );
    rerender(view(false, false));
    expect(slot).toBeEmptyDOMElement();
  });

  it("keeps no stale registration under StrictMode's double mount", () => {
    const view = (second: boolean) => (
      <StrictMode>
        <Shell>
          <ContextBar title="Outer" />
          {second && <ContextBar title="Inner" />}
        </Shell>
      </StrictMode>
    );
    const { container, rerender } = renderV1(view(true));
    const slot = contextSlot(container) as HTMLElement;
    expect(
      within(slot)
        .getAllByRole("heading")
        .map((h) => h.textContent),
    ).toEqual(["Inner"]);
    rerender(view(false));
    expect(
      within(slot)
        .getAllByRole("heading")
        .map((h) => h.textContent),
    ).toEqual(["Outer"]);
    rerender(
      <StrictMode>
        <Shell>page</Shell>
      </StrictMode>,
    );
    expect(slot).toBeEmptyDOMElement();
  });

  it("renders ContextBar inline outside a shell", () => {
    const onValueChange = vi.fn();
    renderV1(
      <>
        <ContextBar title="Workflows" />
        <TabBar
          label="Views"
          tabs={TABS}
          value="parser"
          onValueChange={onValueChange}
        />
      </>,
    );
    expect(
      screen.getByRole("heading", { level: 1, name: "Workflows" }),
    ).toBeInTheDocument();
    // No Back without a target.
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByRole("tablist", { name: "Views" })).toBeInTheDocument();
  });

  it("draws a ContextBar's icon before its title, hidden from assistive tech", () => {
    renderV1(<ContextBar title="Home" icon={LayoutGrid} />);
    const bar = screen
      .getByRole("heading", { level: 1, name: "Home" })
      .closest('[data-slot="context-bar"]');
    const icon = bar?.querySelector("svg");
    expect(icon).toHaveAttribute("aria-hidden", "true");
    expect(icon?.nextElementSibling?.tagName).toBe("H1");
  });

  it("makes main the only scroll container", () => {
    const { container } = renderV1(
      <Shell>
        <Page tabs />
      </Shell>,
    );
    const main = screen.getByRole("main");
    expect(main).toHaveAttribute("id", "v1-main");
    expect(main).toHaveAttribute("tabindex", "-1");
    expect(main).toHaveClass("ui:overflow-y-auto", "ui:px-8", "ui:py-6");
    // The rail scrolls its own list when the window is short (Task 3); every
    // other element of the shell stays put while main scrolls.
    const scrollers = [
      ...container.querySelectorAll<HTMLElement>("[class*='overflow']"),
    ].filter(
      (element) =>
        /overflow(-[xy])?-(auto|scroll)/.test(element.className) &&
        !element.closest('[data-slot="rail"]'),
    );
    expect(scrollers).toEqual([main]);
  });

  it("starts a new path at the top of main, and keeps the place within a path", async () => {
    const { user } = renderV1(
      <Shell>
        <Link to="/acme/workflows">Next page</Link>
        <Link to="?tab=logs">Same page</Link>
      </Shell>,
      { route: "/acme/tools" },
    );
    const main = screen.getByRole("main");
    main.scrollTop = 400;
    await user.click(screen.getByRole("link", { name: "Same page" }));
    expect(main.scrollTop).toBe(400);
    await user.click(screen.getByRole("link", { name: "Next page" }));
    expect(main.scrollTop).toBe(0);
  });

  it("moves focus to main from the skip link", async () => {
    const { user } = renderV1(
      <Shell>
        <Page />
      </Shell>,
    );
    await user.tab();
    const skip = screen.getByRole("link", { name: "Skip to content" });
    expect(skip).toHaveFocus();
    expect(skip).toHaveAttribute("href", "#v1-main");
    await user.keyboard("{Enter}");
    expect(screen.getByRole("main")).toHaveFocus();
  });

  it("filters the rail with the session's viewer and the plugin destinations", () => {
    const { rerender } = renderV1(<Shell>page</Shell>, {
      route: "/example-org/tools",
    });
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(
      within(nav).queryByRole("link", { name: /Agentic Studio/ }),
    ).not.toBeInTheDocument();
    expect(
      within(nav).getByRole("link", { name: "Prompt Studio" }),
    ).toHaveAttribute("href", "/example-org/tools");
    rerender(
      <AppShell
        product={DOCUMENT_STUDIO}
        resolveUrl={() => null}
        pluginDestinations={["agentic-studio"]}
      >
        page
      </AppShell>,
    );
    expect(
      within(screen.getByRole("navigation", { name: "Main" })).getByRole(
        "link",
        { name: "Agentic Studio BETA" },
      ),
    ).toBeInTheDocument();
  });

  it("builds the viewer from the session: a member's Platform flyout has no Access or API keys", async () => {
    const { user } = renderV1(<Shell>page</Shell>, {
      session: makeSession({ role: "user" }),
      route: "/example-org/tools",
    });
    await user.click(screen.getByRole("button", { name: "Platform" }));
    const rows = within(screen.getByRole("menu")).getAllByRole("menuitem");
    expect(rows.map((row) => row.textContent)).toEqual(["General", "Defaults"]);
  });

  it("has no accessibility violations in light, dark and unstract", async () => {
    for (const theme of ["light", "dark", "unstract"] as const) {
      const { container, unmount } = renderV1(
        <Shell>
          <Page tabs />
        </Shell>,
        { theme },
      );
      await expect(container, theme).toHaveNoA11yViolations({
        rules: { region: { enabled: true } },
      });
      unmount();
    }
  });
});

/** A viewport `width` pixels wide, for the max-width queries useMediaQuery reads. */
function viewport(width: number) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((media: string) => {
      const max = /\(max-width: ([\d.]+)px\)/.exec(media);
      return {
        media,
        matches: max ? width <= Number(max[1]) : false,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      };
    }),
  );
}

describe("AppShell for LLMWhisperer", () => {
  function LlmWhispererShell() {
    return (
      <AppShell
        product={LLM_WHISPERER}
        resolveUrl={() => null}
        pluginDestinations={[
          "lw-dashboard",
          "lw-api-keys",
          "lw-playground",
          "lw-account",
        ]}
      >
        <ContextBar
          title="Sample_Acord_Form.pdf"
          back={{
            to: "/llm-whisperer/example-org/playground",
            label: "Back to Playground",
          }}
          subtitle={<span>2 pages</span>}
        />
        <TabBar
          label="Result views"
          tabs={[
            { value: "text", label: "Extracted text" },
            { value: "confidence", label: "Confidence" },
            { value: "raw", label: "Raw response" },
          ]}
          value="text"
          onValueChange={() => undefined}
        />
        <p>Page content</p>
      </AppShell>
    );
  }

  it("lists its four destinations in the rail, in order", () => {
    renderV1(<LlmWhispererShell />, {
      route: "/llm-whisperer/example-org/playground",
    });
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(
      within(nav)
        .getAllByRole("link")
        .map((link) => link.textContent),
    ).toEqual(["Dashboard", "API Keys", "Playground", "My Account"]);
  });

  it("has no accessibility violations in light, dark and unstract", async () => {
    for (const theme of ["light", "dark", "unstract"] as const) {
      const { container, unmount } = renderV1(<LlmWhispererShell />, {
        route: "/llm-whisperer/example-org/playground",
        theme,
      });
      await expect(container, theme).toHaveNoA11yViolations({
        rules: { region: { enabled: true } },
      });
      unmount();
    }
  });
});

describe("AppShell for API Hub", () => {
  const HUB = ["hub-home", "hub-subscriptions", "hub-administration"] as const;

  function ApiHubShell() {
    return (
      <AppShell
        product={API_HUB}
        resolveUrl={() => null}
        pluginDestinations={HUB}
      >
        <ContextBar title="Home" icon={LayoutGrid} />
        <p>Page content</p>
      </AppShell>
    );
  }

  const railLinks = () =>
    within(screen.getByRole("navigation", { name: "Main" }))
      .getAllByRole("link")
      .map((link) => link.textContent);

  it("shows a member Home and Subscriptions, with Home active on /verticals", () => {
    renderV1(<ApiHubShell />, { route: "/verticals" });
    expect(railLinks()).toEqual(["Home", "Subscriptions"]);
    expect(screen.getByRole("link", { name: "Home" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("adds Administration for staff", () => {
    renderV1(<ApiHubShell />, {
      route: "/verticals",
      session: makeSession({ user: { isStaff: true } }),
    });
    expect(railLinks()).toEqual(["Home", "Subscriptions", "Administration"]);
  });

  it("has no accessibility violations in light, dark and unstract", async () => {
    for (const theme of ["light", "dark", "unstract"] as const) {
      const { container, unmount } = renderV1(<ApiHubShell />, {
        route: "/verticals",
        theme,
      });
      await expect(container, theme).toHaveNoA11yViolations({
        rules: { region: { enabled: true } },
      });
      unmount();
    }
  });
});

describe("UnsupportedWidth", () => {
  it("shows the notice below the minimum width and the page at or above it", () => {
    viewport(1023);
    const narrow = renderV1(
      <UnsupportedWidth>
        <p>The editor</p>
      </UnsupportedWidth>,
    );
    expect(
      screen.getByRole("heading", { name: "This screen needs a wider window" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Widen the window to at least 1024 pixels to keep working.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText("The editor")).not.toBeInTheDocument();
    narrow.unmount();

    viewport(1024);
    const wide = renderV1(
      <UnsupportedWidth>
        <p>The editor</p>
      </UnsupportedWidth>,
    );
    expect(screen.getByText("The editor")).toBeInTheDocument();
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
    wide.unmount();
  });

  it("shows the page when matchMedia is missing", () => {
    vi.stubGlobal("matchMedia", undefined);
    renderV1(
      <UnsupportedWidth>
        <p>The editor</p>
      </UnsupportedWidth>,
    );
    expect(screen.getByText("The editor")).toBeInTheDocument();
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  });

  it("follows `min` in its query and its copy", async () => {
    viewport(1279);
    const { container } = renderV1(
      <UnsupportedWidth min={1280}>
        <p>The editor</p>
      </UnsupportedWidth>,
    );
    expect(
      screen.getByText(
        "Widen the window to at least 1280 pixels to keep working.",
      ),
    ).toBeInTheDocument();
    await expect(container).toHaveNoA11yViolations();
  });
});
