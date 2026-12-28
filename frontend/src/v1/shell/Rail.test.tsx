import { act, screen, within } from "@testing-library/react";
import { Drawer } from "@v1/components/ui/overlay";
import { RAIL_NARROW_QUERY } from "@v1/lib/rail";
import { createRailStore } from "@v1/stores/rail";
import { renderV1 } from "@v1/test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  API_HUB,
  DOCUMENT_STUDIO,
  type RailGroup,
  type UrlResolver,
  visibleGroups,
} from "./destinations";
import { Rail, railShortcutLabel } from "./Rail";

const groups: readonly RailGroup[] = visibleGroups(DOCUMENT_STUDIO, {
  role: "admin",
  isAdmin: true,
  isStaff: false,
  pluginDestinations: ["agentic-studio"],
});

const ORDER = [
  "Prompt Studio",
  "Agentic Studio BETA",
  "Workflows",
  "API Deployments",
  "ETL Pipelines",
  "Task Pipelines",
  "Dashboard",
  "Logs",
  "LLMs",
  "Vector DBs",
  "Embedding",
  "Text Extractor",
  "Connectors",
];

function setup({
  route = "/acme/workflows",
  collapsed = false,
  theme,
  outside = false,
  drawer = false,
  rail = groups,
  resolveUrl = () => null,
}: {
  route?: string;
  collapsed?: boolean;
  theme?: "light" | "dark" | "unstract";
  /** Lets user-event click past the open menu's `pointer-events: none`. */
  outside?: boolean;
  /** Adds a modal dialog (v1's Drawer) and its trigger. */
  drawer?: boolean;
  rail?: readonly RailGroup[];
  resolveUrl?: UrlResolver;
} = {}) {
  const store = createRailStore({ storage: null });
  if (collapsed) {
    store.getState().toggle();
  }
  const view = renderV1(
    <>
      <input aria-label="Name" />
      <textarea aria-label="Notes" />
      <select aria-label="Kind">
        <option>a</option>
      </select>
      <div contentEditable data-testid="editor" />
      {drawer && (
        <Drawer
          title="Edit details"
          trigger={<button type="button">Open details</button>}
        >
          details
        </Drawer>
      )}
      <Rail
        groups={rail}
        orgName="acme"
        resolveUrl={resolveUrl}
        store={store}
      />
    </>,
    {
      route,
      theme,
      ...(outside ? { userEventOptions: { pointerEventsCheck: 0 } } : {}),
    },
  );
  return { ...view, store };
}

/** A viewport as wide as `matches` says; the rail reads only RAIL_NARROW_QUERY. */
function viewport(narrow: boolean) {
  const queries: string[] = [];
  vi.stubGlobal(
    "matchMedia",
    vi.fn((media: string) => {
      queries.push(media);
      return {
        media,
        matches: narrow,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      };
    }),
  );
  return queries;
}

// happy-dom's window is 1024 wide, which is narrow; most tests want a wide one.
beforeEach(() => {
  viewport(false);
});

const nav = () => screen.getByRole("navigation", { name: "Main" });

describe("Rail", () => {
  it("lists each group under its label when expanded", () => {
    setup();
    expect(within(nav()).getAllByRole("list")).toHaveLength(4);
    // 9 + 16 (overline line) + 3: the frames' 28px header, text at the same height.
    expect(screen.getByText("BUILD")).toHaveClass(
      "ui:pt-2.25",
      "ui:pb-0.75",
      "ui:text-overline",
    );
    expect(screen.getByRole("list", { name: "SETTINGS" })).toBeInTheDocument();
    expect(screen.queryByRole("separator")).toBeNull();
    expect(
      screen.getByRole("link", { name: "Agentic Studio BETA" }),
    ).toHaveTextContent("Agentic StudioBETA");
  });

  it("keeps every destination reachable by name when collapsed", () => {
    setup({ collapsed: true });
    const workflows = screen.getByRole("link", { name: "Workflows" });
    expect(workflows).toHaveAttribute("href", "/acme/workflows");
    expect(workflows).toHaveAttribute("aria-current", "page");
    expect(workflows).toHaveTextContent("");
    expect(screen.queryByText("BUILD")).toBeNull();
    expect(screen.getAllByRole("separator")).toHaveLength(3);
  });

  it("keeps each link's name the same in both rail states", () => {
    const { store } = setup();
    for (const state of ["expanded", "collapsed"]) {
      expect(store.getState().state).toBe(state);
      for (const name of ORDER) {
        expect(screen.getByRole("link", { name })).toBeInTheDocument();
      }
      expect(
        screen.getByRole("button", { name: "Platform" }),
      ).toBeInTheDocument();
      act(() => store.getState().toggle());
    }
  });

  it("marks only the most specific match active: Subscriptions, not API Hub's Home", () => {
    const rail = visibleGroups(API_HUB, {
      role: "user",
      isAdmin: false,
      isStaff: false,
      pluginDestinations: ["hub-home", "hub-subscriptions"],
    });
    setup({ route: "/verticals/subscriptions", rail });
    expect(screen.getByRole("link", { name: "Subscriptions" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Home" })).not.toHaveAttribute(
      "aria-current",
    );
  });

  it("marks only the active destination with aria-current", () => {
    setup({ route: "/acme/lookups/12" });
    expect(screen.getByRole("link", { name: "Prompt Studio" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Workflows" })).not.toHaveAttribute(
      "aria-current",
    );
  });

  const focusItem = (role: "link" | "button", name: string) => {
    const item = screen.getByRole(role, { name });
    act(() => item.focus());
    return item;
  };
  const bubble = () => document.querySelector('[data-slot="tooltip"]');
  // A link (RailItem) and a flyout trigger (PlatformFlyout) share one rule.
  const KINDS = [
    ["link", "Workflows", "Build no-code data workflows for unstructured data"],
    ["button", "Platform", "Settings for the platform"],
  ] as const;
  const undescribed: readonly RailGroup[] = groups.map((group) => ({
    ...group,
    items: group.items.map((item) => ({ ...item, description: undefined })),
  }));

  it.each(
    KINDS,
  )("describes a %s by its tooltip, expanded and collapsed", (role, name, description) => {
    const { store } = setup();
    const expanded = focusItem(role, name);
    expect(expanded).toHaveAccessibleDescription(description);
    expect(bubble()).toHaveTextContent(new RegExp(`^${description}$`));
    act(() => expanded.blur());
    act(() => store.getState().toggle());
    const collapsed = focusItem(role, name);
    expect(collapsed).toHaveAccessibleDescription(description);
    // The bubble repeats `content` for screen readers when it has a title.
    expect(bubble()).toHaveTextContent(new RegExp(`^${name}${description}`));
    expect(bubble()).toHaveAttribute("data-side", "right");
  });

  it.each(
    KINDS,
  )("gives a %s without a description no tooltip when expanded, and its label alone when collapsed", (role, name) => {
    const { store } = setup({ rail: undescribed });
    const expanded = focusItem(role, name);
    expect(expanded).toHaveFocus();
    expect(bubble()).toBeNull();
    expect(expanded).not.toHaveAccessibleDescription();
    act(() => expanded.blur());
    act(() => store.getState().toggle());
    focusItem(role, name);
    expect(bubble()).toHaveTextContent(new RegExp(`^${name}$`));
    expect(bubble()).toHaveAttribute("data-side", "right");
  });

  it.each(
    KINDS,
  )("keeps focus on a %s without a description as the rail toggles", (role, name) => {
    const { store } = setup({ rail: undescribed });
    const item = focusItem(role, name);
    act(() => store.getState().toggle());
    expect(item).toHaveFocus();
    act(() => store.getState().toggle());
    expect(item).toHaveFocus();
  });

  it("renders its toggle and no items when given no groups", () => {
    setup({ rail: [] });
    expect(
      screen.getByRole("button", { name: "Collapse sidebar" }),
    ).toBeInTheDocument();
    expect(within(nav()).queryAllByRole("list")).toHaveLength(0);
    expect(within(nav()).queryAllByRole("link")).toHaveLength(0);
  });

  it("toggles from the head-row button, which names the action and the nav it controls", async () => {
    const { user, store } = setup();
    const toggle = screen.getByRole("button", { name: "Collapse sidebar" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveAttribute("aria-controls", nav().id);
    await user.click(toggle);
    expect(store.getState().state).toBe("collapsed");
    const expand = screen.getByRole("button", { name: "Expand sidebar" });
    expect(expand).toHaveAttribute("aria-expanded", "false");
  });

  it("shows the shortcut in the toggle's tooltip", () => {
    setup();
    const toggle = screen.getByRole("button", { name: "Collapse sidebar" });
    act(() => toggle.focus());
    expect(toggle).toHaveAccessibleDescription(
      railShortcutLabel(navigator.platform),
    );
  });

  it("labels the shortcut ⌘B on Apple platforms and Ctrl+B elsewhere", () => {
    expect(railShortcutLabel("MacIntel")).toBe("⌘B");
    expect(railShortcutLabel("iPhone")).toBe("⌘B");
    expect(railShortcutLabel("Win32")).toBe("Ctrl+B");
    expect(railShortcutLabel("Linux x86_64")).toBe("Ctrl+B");
    expect(railShortcutLabel("")).toBe("Ctrl+B");
  });

  /** A keydown as a browser sends it (bubbling, cancelable), dispatched on `target`. */
  const keydown = (init: KeyboardEventInit, target: EventTarget = window) => {
    const event = new KeyboardEvent("keydown", {
      bubbles: true,
      cancelable: true,
      ...init,
    });
    act(() => {
      target.dispatchEvent(event);
    });
    return event;
  };
  const CTRL_B = { key: "b", code: "KeyB", ctrlKey: true } as const;

  describe("the platform's modifier", () => {
    const onPlatform = (platform: string) =>
      vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
    afterEach(() => vi.restoreAllMocks());

    it.each([
      ["MacIntel", "Meta", "Control"],
      ["Win32", "Control", "Meta"],
    ])("on %s toggles on %s+B and ignores %s+B", async (platform, used, ignored) => {
      onPlatform(platform);
      const { user, store } = setup();
      await user.keyboard(`{${ignored}>}b{/${ignored}}`);
      expect(store.getState().state).toBe("expanded");
      await user.keyboard(`{${used}>}b{/${used}}`);
      expect(store.getState().state).toBe("collapsed");
    });

    it.each([
      "MacIntel",
      "Win32",
    ])("ignores ⌘ and Ctrl held together on %s", async (platform) => {
      onPlatform(platform);
      const { user, store } = setup();
      await user.keyboard("{Meta>}{Control>}b{/Control}{/Meta}");
      expect(store.getState().state).toBe("expanded");
    });

    it.each([
      {
        layout: "B by position on a non-Latin layout",
        key: "и",
        code: "KeyB",
        state: "collapsed",
      },
      {
        layout: "b typed by another key",
        key: "b",
        code: "KeyN",
        state: "collapsed",
      },
      {
        layout: "x typed by the B key",
        key: "x",
        code: "KeyB",
        state: "expanded",
      },
    ])("$layout leaves the rail $state", ({ key, code, state }) => {
      onPlatform("Linux x86_64");
      const { store } = setup();
      keydown({ key, code, ctrlKey: true });
      expect(store.getState().state).toBe(state);
    });
  });

  it("ignores a held Ctrl+B's repeated keydowns", () => {
    const { store } = setup();
    keydown({ ...CTRL_B, repeat: false });
    keydown({ ...CTRL_B, repeat: true });
    expect(store.getState().state).toBe("collapsed");
  });

  it("prevents the browser's own Ctrl+B", () => {
    setup();
    expect(keydown(CTRL_B).defaultPrevented).toBe(true);
  });

  it("ignores B with Alt or Shift, or without a modifier", async () => {
    const { user, store } = setup();
    await user.keyboard("{Control>}{Alt>}b{/Alt}{/Control}");
    await user.keyboard("{Control>}{Shift>}B{/Shift}{/Control}");
    await user.keyboard("b");
    expect(store.getState().state).toBe("expanded");
  });

  it("does not toggle on Ctrl+B typed into an input", async () => {
    const { user, store } = setup();
    for (const name of ["Name", "Notes", "Kind"]) {
      act(() => screen.getByLabelText(name).focus());
      await user.keyboard("{Control>}b{/Control}");
    }
    expect(store.getState().state).toBe("expanded");
  });

  it("does not toggle on Ctrl+B inside a contenteditable", () => {
    const { store } = setup();
    const inner = document.createElement("p");
    screen.getByTestId("editor").append(inner);
    keydown(CTRL_B, inner);
    expect(store.getState().state).toBe("expanded");
  });

  it("ignores a Ctrl+B another handler has already claimed", () => {
    const { store } = setup();
    const claim = (event: Event) => event.preventDefault();
    document.addEventListener("keydown", claim);
    try {
      keydown(CTRL_B, document.body);
    } finally {
      document.removeEventListener("keydown", claim);
    }
    expect(store.getState().state).toBe("expanded");
  });

  it.each([
    {
      layer: "the Platform flyout",
      drawer: false,
      opener: "Platform",
      role: "menu",
      name: "Platform",
    },
    {
      layer: "a modal dialog",
      drawer: true,
      opener: "Open details",
      role: "dialog",
      name: "Edit details",
    },
  ] as const)("ignores Ctrl+B while $layer is open, and toggles again once it closes", async ({
    drawer,
    opener,
    role,
    name,
  }) => {
    const { user, store } = setup({ drawer });
    await user.click(screen.getByRole("button", { name: opener }));
    expect(screen.getByRole(role, { name })).toBeInTheDocument();
    await user.keyboard("{Control>}b{/Control}");
    expect(store.getState().state).toBe("expanded");
    // Ignored, so not prevented either: the key stays the page's.
    expect(keydown(CTRL_B).defaultPrevented).toBe(false);
    expect(store.getState().state).toBe("expanded");

    await user.keyboard("{Escape}");
    expect(screen.queryByRole(role)).toBeNull();
    await user.keyboard("{Control>}b{/Control}");
    expect(store.getState().state).toBe("collapsed");
  });

  it("stops listening once unmounted", async () => {
    const { user, store, unmount } = setup();
    unmount();
    await user.keyboard("{Control>}b{/Control}");
    expect(store.getState().state).toBe("expanded");
  });

  it("follows the narrow-viewport query into the store", () => {
    const queries = viewport(true);
    const { store } = setup();
    expect(queries).toContain(RAIL_NARROW_QUERY);
    expect(store.getState().narrow).toBe(true);
    expect(store.getState().state).toBe("collapsed");
    expect(
      screen.getByRole("button", { name: "Expand sidebar" }),
    ).toBeInTheDocument();
  });

  it("opens the Platform flyout on click and lists its rows as links", async () => {
    for (const collapsed of [false, true]) {
      const { user, unmount } = setup({ collapsed });
      const platform = screen.getByRole("button", { name: "Platform" });
      expect(platform).toHaveAttribute("aria-haspopup", "menu");
      await user.click(platform);
      const menu = screen.getByRole("menu");
      expect(menu).toHaveClass("ui:w-67");
      expect(menu).toHaveAttribute("data-side", "right");
      const rows = within(menu).getAllByRole("menuitem");
      expect(rows.map((row) => row.textContent)).toEqual([
        "General",
        "Access",
        "API keys",
        "Defaults",
      ]);
      expect(
        within(menu).getByRole("menuitem", { name: "API keys" }),
      ).toHaveAttribute("href", "/acme/settings/platform-api-keys");
      expect(
        within(menu).getByRole("menuitem", { name: "General" }),
      ).toHaveAttribute("href", "/acme/settings/platform");
      unmount();
    }
  });

  it("navigates client-side from a flyout row and closes it", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: "Platform" }));
    await user.click(screen.getByRole("menuitem", { name: "Defaults" }));
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.getByRole("button", { name: "Platform" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("closes the flyout on Escape and returns focus to Platform", async () => {
    const { user } = setup();
    const platform = screen.getByRole("button", { name: "Platform" });
    await user.click(platform);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(platform).toHaveFocus();
  });

  it("closes the flyout on a click outside", async () => {
    const { user } = setup({ outside: true });
    await user.click(screen.getByRole("button", { name: "Platform" }));
    await user.click(document.body);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("links a flyout row with a live v1 page there, and shows Platform active on it", async () => {
    const pattern = "/:orgName/platform/general";
    // General goes live in v1; the other rows stay on v0.
    const live = groups.map((group) => ({
      ...group,
      items: group.items.map((item) =>
        item.menu
          ? {
              ...item,
              menu: item.menu.map((row) =>
                row.id === "general"
                  ? {
                      ...row,
                      page: { key: "UN40", pattern },
                      activeOn: [pattern],
                    }
                  : row,
              ),
            }
          : item,
      ),
    }));
    const { user } = setup({
      route: "/acme/platform/general",
      rail: live,
      resolveUrl: (page, _pattern, { orgName }) =>
        page === "UN40" ? `/${orgName}/platform/general` : null,
    });
    const platform = screen.getByRole("button", { name: "Platform" });
    expect(platform).toHaveAttribute("aria-current", "page");
    await user.click(platform);
    const general = screen.getByRole("menuitem", { name: "General" });
    expect(general).toHaveAttribute("href", "/acme/platform/general");
    expect(general).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("menuitem", { name: "Defaults" })).toHaveAttribute(
      "href",
      "/acme/settings/triad",
    );
  });

  it("shows Platform active when one of its rows is", () => {
    setup({ route: "/acme/settings/agent-kv-keys" });
    expect(screen.getByRole("button", { name: "Platform" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(
      screen.getByRole("link", { name: "Connectors" }),
    ).not.toHaveAttribute("aria-current");
  });

  it("walks every destination with Tab in rail order", async () => {
    const { user } = setup();
    act(() => screen.getByRole("button", { name: "Collapse sidebar" }).focus());
    for (const name of ORDER) {
      await user.tab();
      expect(screen.getByRole("link", { name })).toHaveFocus();
    }
    await user.tab();
    expect(screen.getByRole("button", { name: "Platform" })).toHaveFocus();
  });

  it("scrolls its item list rather than the page", () => {
    setup();
    expect(nav()).toHaveClass("ui:overflow-y-auto");
  });

  it("has no accessibility violations expanded and collapsed", async () => {
    for (const theme of ["light", "dark", "unstract"] as const) {
      for (const collapsed of [false, true]) {
        const { container, unmount } = setup({ collapsed, theme });
        await expect(container).toHaveNoA11yViolations();
        unmount();
      }
    }
  });
});
