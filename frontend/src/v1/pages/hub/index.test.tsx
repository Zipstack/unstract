import { screen } from "@testing-library/react";
import { buildRegistry, makeSlot, PluginProvider } from "@v1/lib/plugins";
import { renderV1 } from "@v1/test";
import type { JSX } from "react";
import { describe, expect, it } from "vitest";
import { HubHomePage, HubSubscriptionsPage } from "./index";

const registry = buildRegistry(
  [
    {
      id: "hub",
      distributions: ["cloud"],
      slots: {
        "page.hub-home": async () => ({ default: () => <p>Catalogue</p> }),
        "page.hub-subscriptions": async () => ({
          default: () => <p>Subscriptions body</p>,
        }),
      },
    },
  ],
  "cloud",
);

const withPlugin = (page: JSX.Element) => (
  <PluginProvider slot={makeSlot(registry, () => undefined)}>
    {page}
  </PluginProvider>
);

describe("API Hub host pages", () => {
  it.each([
    ["Home", <HubHomePage key="home" />, "Catalogue"],
    [
      "Subscriptions",
      <HubSubscriptionsPage key="subs" />,
      "Subscriptions body",
    ],
  ])("%s renders the plugin's page", async (_name, page, text) => {
    renderV1(withPlugin(page));
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("says the page could not load, with Reload, when no plugin fills it", () => {
    renderV1(<HubSubscriptionsPage />);
    expect(
      screen.getByText("This page could not be loaded."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  });
});
