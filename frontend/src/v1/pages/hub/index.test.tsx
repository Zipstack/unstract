import { screen } from "@testing-library/react";
import {
  buildRegistry,
  makeSlot,
  type PluginManifest,
  PluginProvider,
} from "@v1/lib/plugins";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { renderV1 } from "@v1/test";
import type { JSX } from "react";
import { describe, expect, it, vi } from "vitest";
import { HubHomePage, HubSubscriptionsPage } from "./index";

/** The page with a cloud plugin filling `slots`. */
function renderFilled(page: JSX.Element, slots: PluginManifest["slots"]) {
  const registry = buildRegistry(
    [{ id: "hub", distributions: ["cloud"], slots }],
    "cloud",
  );
  return renderV1(
    <PluginProvider slot={makeSlot(registry, () => undefined)}>
      {page}
    </PluginProvider>,
  );
}

const title = (name: string) => screen.getByRole("heading", { level: 1, name });

describe("API Hub host pages", () => {
  it.each([
    ["Home", <HubHomePage key="home" />, "Catalogue"],
    [
      "Subscriptions",
      <HubSubscriptionsPage key="subs" />,
      "Subscriptions body",
    ],
  ])("%s renders the plugin's page", async (_name, page, text) => {
    renderFilled(page, {
      "page.hub-home": async () => ({ default: () => <p>Catalogue</p> }),
      "page.hub-subscriptions": async () => ({
        default: () => <p>Subscriptions body</p>,
      }),
    });
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("shows its title and a skeleton, not an error, while the plugin loads", () => {
    renderFilled(<HubSubscriptionsPage />, {
      "page.hub-subscriptions": () => new Promise(() => undefined),
    });
    expect(title("My Subscriptions")).toBeInTheDocument();
    expect(screen.getByTestId(STATE_TEST_IDS.loading)).toBeInTheDocument();
    expect(screen.queryByTestId(STATE_TEST_IDS.error)).toBeNull();
  });

  it("says the page could not load, with Reload, when the plugin fails", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    renderFilled(<HubHomePage />, {
      "page.hub-home": () => Promise.reject(new Error("chunk gone")),
    });
    expect(await screen.findByTestId(STATE_TEST_IDS.error)).toHaveTextContent(
      "This page could not be loaded.",
    );
    expect(title("Home")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  });

  it("says the page is not in this build, with no Reload, when no plugin fills it", () => {
    renderV1(<HubSubscriptionsPage />);
    expect(title("My Subscriptions")).toBeInTheDocument();
    expect(
      screen.getByText("This page is not available in this build."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reload" })).toBeNull();
  });
});
