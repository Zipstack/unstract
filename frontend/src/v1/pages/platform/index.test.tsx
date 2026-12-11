import { act, screen, waitFor, within } from "@testing-library/react";
import { ConfirmHost } from "@v1/components/ui/dialog";
import { DEFAULT_SESSION, mockApi, renderV1 } from "@v1/test";
import { platformHandlers } from "@v1/test/fixtures/platform";
import { useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { PlatformPage } from "./index";
import { tabFromPath, tabPath } from "./tabs";

const ORG = DEFAULT_SESSION.organization.urlName;

/** Lets a confirm request that was wrongly made reach the screen. */
const settle = () => act(() => new Promise((r) => setTimeout(r, 50)));

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

function open(route: string) {
  mockApi(...platformHandlers(DEFAULT_SESSION));
  return renderV1(
    <>
      <PlatformPage />
      <ConfirmHost />
      <Where />
    </>,
    { route, path: "/:orgName/settings/platform/*" },
  );
}

describe("tabs", () => {
  it("reads the tab from the path", () => {
    expect(tabFromPath("/acme/settings/platform")).toBe("general");
    expect(tabFromPath("/acme/settings/platform/defaults")).toBe("defaults");
    expect(tabFromPath("/acme/settings/platform/api-keys/x")).toBe("api-keys");
    expect(tabFromPath("/acme/settings/platform/nope")).toBe("general");
    expect(tabFromPath("/acme/elsewhere")).toBe("general");
  });

  it("builds each tab's URL, encoding the organisation", () => {
    expect(tabPath("a b", "general")).toBe("/a%20b/settings/platform");
    expect(tabPath("acme", "audit-log")).toBe(
      "/acme/settings/platform/audit-log",
    );
  });
});

describe("PlatformPage", () => {
  it("is one page with five tabs, General first", async () => {
    const { container } = open(`/${ORG}/settings/platform`);
    expect(
      screen.getByRole("heading", { level: 1, name: "Platform" }),
    ).toBeVisible();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "General",
      "Access",
      "API keys",
      "Defaults",
      "Audit log",
    ]);
    expect(screen.getByRole("tab", { name: "General" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(await screen.findByTestId("platform-general")).toBeVisible();
    await screen.findByRole("textbox", { name: "Interval (minutes)" });
    await expect(container).toHaveNoA11yViolations();
  });

  it("opens the tab its URL names, and a tab change moves the URL", async () => {
    const { user } = open(`/${ORG}/settings/platform/defaults`);
    expect(await screen.findByTestId("platform-defaults")).toBeVisible();
    await user.click(screen.getByRole("tab", { name: "Access" }));
    expect(screen.getByTestId("where")).toHaveTextContent(
      `/${ORG}/settings/platform/access`,
    );
    expect(screen.getByTestId("platform-tab-pending")).toHaveTextContent(
      "Access is not built yet.",
    );
    await user.click(screen.getByRole("tab", { name: "General" }));
    expect(screen.getByTestId("where")).toHaveTextContent(
      `/${ORG}/settings/platform`,
    );
  });

  it("asks before leaving General with an unsaved change, and stays when told to", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const { user } = open(`/${ORG}/settings/platform`);
    const field = await screen.findByRole("textbox", {
      name: "Interval (minutes)",
    });
    await user.clear(field);
    await user.type(field, "15");
    await user.click(screen.getByRole("tab", { name: "Defaults" }));
    const ask = await screen.findByRole("alertdialog", {
      name: "Discard unsaved changes?",
    });
    vi.setSystemTime(Date.now() + 1000);
    await user.click(within(ask).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(ask).not.toBeInTheDocument());
    // The dialog hands focus back to the tab, and the tabs select on focus:
    // that must not ask again.
    act(() => screen.getByRole("tab", { name: "Defaults" }).focus());
    await settle();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByTestId("where")).toHaveTextContent(
      `/${ORG}/settings/platform`,
    );
    expect(field).toHaveValue("15");

    await user.click(screen.getByRole("tab", { name: "Defaults" }));
    await screen.findByRole("alertdialog");
    vi.setSystemTime(Date.now() + 1000);
    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(await screen.findByTestId("platform-defaults")).toBeVisible();
    expect(screen.getByTestId("where")).toHaveTextContent(
      `/${ORG}/settings/platform/defaults`,
    );

    // General's check left with it: Defaults leaves without asking.
    await user.click(screen.getByRole("tab", { name: "Access" }));
    expect(screen.getByTestId("where")).toHaveTextContent(
      `/${ORG}/settings/platform/access`,
    );
    await settle();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    vi.useRealTimers();
  });
});
