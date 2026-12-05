import { screen } from "@testing-library/react";
import { buildRegistry, makeSlot, PluginProvider } from "@v1/lib/plugins";
import { makeSession, renderV1 } from "@v1/test";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { DOCUMENT_STUDIO } from "./destinations";
import { TopBar, type TopBarProps } from "./TopBar";

const session = makeSession({
  organization: { id: "org-7", name: "Zipstack Inc", urlName: "zip stack" },
  user: { displayName: "Tanushree Daga" },
});

function setup(props: Partial<TopBarProps> = {}, wrap = (n: ReactNode) => n) {
  return renderV1(wrap(<TopBar product={DOCUMENT_STUDIO} {...props} />), {
    session,
  });
}

const divider = (container: HTMLElement) =>
  container.querySelector('[data-slot="top-bar-divider"]');

describe("TopBar", () => {
  it("is a header that shows the product's name when no plugin fills the switcher", () => {
    setup();
    const header = screen.getByRole("banner");
    expect(header.tagName).toBe("HEADER");
    const name = screen.getByText("Document Studio");
    expect(name).toHaveClass("ui:text-body", "ui:font-semibold");
    // The identity is not a control.
    expect(name.closest("a, button")).toBeNull();
  });

  it("a plugin's product switcher replaces the identity", async () => {
    const registry = buildRegistry(
      [
        {
          id: "switcher",
          distributions: ["cloud"],
          slots: {
            "shell.product-switcher": async () => ({
              default: () => <button type="button">Switch product</button>,
            }),
          },
        },
      ],
      "cloud",
    );
    setup({}, (node) => (
      <PluginProvider slot={makeSlot(registry, () => undefined)}>
        {node}
      </PluginProvider>
    ));
    expect(
      await screen.findByRole("button", { name: "Switch product" }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Document Studio")).not.toBeInTheDocument();
  });

  it("without handlers there is no Search or Notifications button and no divider (R3)", () => {
    const { container } = setup();
    expect(
      screen.queryByRole("button", { name: "Search" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Notifications" }),
    ).not.toBeInTheDocument();
    expect(divider(container)).toBeNull();
  });

  it("each trigger calls its own handler, and the divider shows", async () => {
    const onOpenSearch = vi.fn();
    const onOpenNotifications = vi.fn();
    const { user, container } = setup({ onOpenSearch, onOpenNotifications });
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(onOpenSearch).toHaveBeenCalledOnce();
    expect(onOpenNotifications).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Notifications" }));
    expect(onOpenNotifications).toHaveBeenCalledOnce();
    expect(divider(container)).not.toBeNull();
  });

  it("draws both triggers in the sidebar tokens, as the rail toggle", () => {
    setup({ onOpenSearch: vi.fn(), onOpenNotifications: vi.fn() });
    for (const name of ["Search", "Notifications"]) {
      const trigger = screen.getByRole("button", { name });
      expect(trigger).toHaveClass(
        "ui:text-sidebar-muted-foreground",
        "ui:not-disabled:hover:bg-sidebar-accent",
        "ui:not-disabled:hover:text-sidebar-foreground",
      );
      // The page-token ghost colours are replaced, not stacked.
      expect(trigger).not.toHaveClass(
        "ui:text-muted-foreground",
        "ui:not-disabled:hover:bg-accent",
      );
    }
  });

  it("one handler shows only its trigger, with the divider", () => {
    const { container } = setup({ onOpenNotifications: vi.fn() });
    expect(
      screen.queryByRole("button", { name: "Search" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Notifications" }),
    ).toBeInTheDocument();
    expect(divider(container)).not.toBeNull();
  });

  it("shows the session's organisation and the account menu, in that order", () => {
    setup({ onOpenSearch: vi.fn() });
    const org = screen.getByRole("button", {
      name: "Organisation: Zipstack Inc",
    });
    const account = screen.getByRole("button", { name: "Account menu" });
    const search = screen.getByRole("button", { name: "Search" });
    expect(org).toHaveTextContent("Zipstack Inc");
    expect(search.compareDocumentPosition(org)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(org.compareDocumentPosition(account)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("the account menu's profile link uses the encoded organisation URL name", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: "Account menu" }));
    expect(
      await screen.findByRole("menuitem", { name: "Profile & preferences" }),
    ).toHaveAttribute("href", "/zip%20stack/profile");
  });

  it("has no axe violations, with and without the triggers", async () => {
    const bare = setup();
    await expect(bare.container).toHaveNoA11yViolations();
    bare.unmount();
    const full = setup({
      onOpenSearch: vi.fn(),
      onOpenNotifications: vi.fn(),
    });
    await expect(full.container).toHaveNoA11yViolations();
  });
});
