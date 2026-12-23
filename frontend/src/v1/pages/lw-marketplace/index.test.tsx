import { screen } from "@testing-library/react";
import { SessionProvider, useOptionalSession } from "@v1/lib/session";
import { type HostPage, itHostsPluginPage, renderHostPage } from "@v1/test";
import { expect, it } from "vitest";
import { LlmWhispererMarketplacePage } from "./index";

const page: HostPage<"page.lw-marketplace"> = {
  Page: LlmWhispererMarketplacePage,
  slot: "page.lw-marketplace",
  feature: "marketplace activation",
  filledText: "Confirming purchase",
};

itHostsPluginPage(page);

it("renders the plugin's page for a guest, who has no session", async () => {
  function Filler() {
    return <p>{useOptionalSession() ? "signed in" : "signed out"}</p>;
  }
  renderHostPage(
    page,
    async () => ({ default: Filler }),
    (ui) => <SessionProvider session={null}>{ui}</SessionProvider>,
  );
  expect(await screen.findByText("signed out")).toBeInTheDocument();
});
