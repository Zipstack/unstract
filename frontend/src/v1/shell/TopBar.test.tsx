import { screen } from "@testing-library/react";
import { IconButton } from "@v1/components/ui/button";
import { SearchField } from "@v1/components/ui/form";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@v1/components/ui/overlay";
import { SHELL_ICONS } from "@v1/lib/icons";
import { buildRegistry, makeSlot, PluginProvider } from "@v1/lib/plugins";
import { makeSession, renderV1 } from "@v1/test";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";
import { API_HUB, DOCUMENT_STUDIO } from "./destinations";
import { SIDEBAR_ICON_BUTTON_CLASS } from "./sidebar";
import { TopBar, type TopBarProps } from "./TopBar";

const session = makeSession({
  organization: { id: "org-7", name: "Zipstack Inc", urlName: "zip stack" },
  user: { displayName: "Tanushree Daga" },
});

const SEARCH = <IconButton aria-label="Search" icon={SHELL_ICONS.search} />;
const BELL = (
  <IconButton aria-label="Notifications" icon={SHELL_ICONS.notifications} />
);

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

  it("shows the name alone for a product without a mark of its own", () => {
    setup({ product: API_HUB });
    expect(screen.getByText("API Hub")).toBeInTheDocument();
    expect(screen.getByRole("banner").querySelector("img")).toBeNull();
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

  it("without controls there is no Search or Notifications control and no divider", () => {
    const { container } = setup();
    expect(
      screen.queryByRole("button", { name: "Search" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Notifications" }),
    ).not.toBeInTheDocument();
    expect(divider(container)).toBeNull();
  });

  it("renders the consumer's controls before the divider", () => {
    const { container } = setup({ search: SEARCH, notifications: BELL });
    const search = screen.getByRole("button", { name: "Search" });
    const bell = screen.getByRole("button", { name: "Notifications" });
    const line = divider(container);
    expect(line).not.toBeNull();
    expect(search.compareDocumentPosition(bell)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(bell.compareDocumentPosition(line as Node)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("one control shows alone, with the divider", () => {
    const { container } = setup({ notifications: BELL });
    expect(
      screen.queryByRole("button", { name: "Search" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Notifications" }),
    ).toBeInTheDocument();
    expect(divider(container)).not.toBeNull();
  });

  it("hides the divider when the controls passed render nothing", () => {
    // jsdom loads no Tailwind CSS, so this checks the structure the classes
    // act on: an empty controls group the divider follows as its peer.
    const Nothing = () => null;
    const { container } = setup({ notifications: <Nothing /> });
    const line = divider(container);
    const controls = line?.previousElementSibling;
    expect(controls).toHaveAttribute("data-slot", "top-bar-controls");
    expect(controls?.matches(":empty")).toBe(true);
    expect(controls).toHaveClass("ui:peer", "ui:empty:hidden");
    expect(line).toHaveClass("ui:peer-empty:hidden");
  });

  it("keeps the divider's peer non-empty when a control renders", () => {
    const { container } = setup({ search: SEARCH });
    const controls = divider(container)?.previousElementSibling;
    expect(controls).toHaveAttribute("data-slot", "top-bar-controls");
    expect(controls?.matches(":empty")).toBe(false);
    expect(controls).toContainElement(
      screen.getByRole("button", { name: "Search" }),
    );
  });

  it("a consumer's popover anchors to its own trigger and returns focus to it", async () => {
    const search = (
      <Popover>
        <PopoverTrigger asChild>
          <IconButton
            aria-label="Search"
            icon={SHELL_ICONS.search}
            className={SIDEBAR_ICON_BUTTON_CLASS}
          />
        </PopoverTrigger>
        <PopoverContent title="Search">
          <SearchField aria-label="Search everything" />
        </PopoverContent>
      </Popover>
    );
    const { user } = setup({ search });
    const trigger = screen.getByRole("button", { name: "Search" });
    await user.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const popover = await screen.findByRole("dialog", { name: "Search" });
    expect(popover).toContainElement(document.activeElement as HTMLElement);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("shows the session's organisation and the account menu, in that order", () => {
    setup({ search: SEARCH });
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

  it("has no axe violations, with and without the controls", async () => {
    const bare = setup();
    await expect(bare.container).toHaveNoA11yViolations();
    bare.unmount();
    const full = setup({ search: SEARCH, notifications: BELL });
    await expect(full.container).toHaveNoA11yViolations();
  });
});
