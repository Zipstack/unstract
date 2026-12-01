import { screen, within } from "@testing-library/react";
import { Button } from "@v1/components/ui/button";
import { useRailStore } from "@v1/stores/rail";
import { mockMatchMedia, renderV1 } from "@v1/test";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "./AppShell";
import { ContextBar, TabBar } from "./bars";
import { DOCUMENT_STUDIO } from "./destinations";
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
        /ui:overflow(-[xy])?-(auto|scroll)/.test(element.className) &&
        !element.closest('[data-slot="rail"]'),
    );
    expect(scrollers).toEqual([main]);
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
