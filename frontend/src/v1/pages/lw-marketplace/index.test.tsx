import { render, screen } from "@testing-library/react";
import {
  buildRegistry,
  makeSlot,
  type PluginManifest,
  PluginProvider,
} from "@v1/lib/plugins";
import { SessionProvider, useOptionalSession } from "@v1/lib/session";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";
import { LlmWhispererMarketplacePage } from "./index";

type Filler = NonNullable<
  NonNullable<PluginManifest["slots"]>["page.lw-marketplace"]
>;

function renderFilled(
  load: Filler,
  wrap: (ui: ReactNode) => ReactNode = (ui) => ui,
) {
  const manifest: PluginManifest = {
    id: "llm-whisperer",
    distributions: ["cloud"],
    slots: { "page.lw-marketplace": load },
  };
  const slot = makeSlot(buildRegistry([manifest], "cloud"), vi.fn());
  return render(
    <PluginProvider slot={slot}>
      {wrap(<LlmWhispererMarketplacePage />)}
    </PluginProvider>,
  );
}

it("says marketplace activation is not available when no plugin fills the page", async () => {
  const { container } = render(<LlmWhispererMarketplacePage />);
  expect(screen.getByTestId(STATE_TEST_IDS.empty)).toBeInTheDocument();
  expect(
    screen.getByRole("heading", {
      name: "Marketplace activation is not available in this build",
    }),
  ).toBeInTheDocument();
  await expect(container).toHaveNoA11yViolations();
});

it("renders the plugin's page when one fills the slot", async () => {
  renderFilled(async () => ({ default: () => <p>Confirming purchase</p> }));
  expect(await screen.findByText("Confirming purchase")).toBeInTheDocument();
  expect(screen.queryByText(/not available/)).not.toBeInTheDocument();
});

it("renders the plugin's page for a guest, who has no session", async () => {
  function Filler() {
    return <p>{useOptionalSession() ? "signed in" : "signed out"}</p>;
  }
  renderFilled(
    async () => ({ default: Filler }),
    (ui) => <SessionProvider session={null}>{ui}</SessionProvider>,
  );
  expect(await screen.findByText("signed out")).toBeInTheDocument();
});

it("shows a skeleton, not the fallback, while the plugin loads", () => {
  renderFilled(() => new Promise(() => undefined));
  expect(screen.getByTestId(STATE_TEST_IDS.loading)).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent(
    "Loading marketplace activation",
  );
  expect(screen.queryByText(/not available/)).not.toBeInTheDocument();
});

it("shows an error with a reload when the plugin fails to load", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  const { container } = renderFilled(() =>
    Promise.reject(new Error("chunk gone")),
  );
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveAttribute("data-testid", STATE_TEST_IDS.error);
  expect(alert).toHaveTextContent("Marketplace activation could not be loaded");
  expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  await expect(container).toHaveNoA11yViolations();
});
