import { render, screen } from "@testing-library/react";
import {
  buildRegistry,
  makeSlot,
  type PluginManifest,
  PluginProvider,
} from "@v1/lib/plugins";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { expect, it, vi } from "vitest";
import { LlmWhispererCheckoutPage } from "./index";

type Filler = NonNullable<
  NonNullable<PluginManifest["slots"]>["page.lw-checkout"]
>;

function renderFilled(load: Filler) {
  const manifest: PluginManifest = {
    id: "llm-whisperer",
    distributions: ["cloud"],
    slots: { "page.lw-checkout": load },
  };
  const slot = makeSlot(buildRegistry([manifest], "cloud"), vi.fn());
  return render(
    <PluginProvider slot={slot}>
      <LlmWhispererCheckoutPage />
    </PluginProvider>,
  );
}

it("says custom plan checkout is not available when no plugin fills the page", async () => {
  const { container } = render(<LlmWhispererCheckoutPage />);
  expect(screen.getByTestId(STATE_TEST_IDS.empty)).toBeInTheDocument();
  expect(
    screen.getByRole("heading", {
      name: "Custom plan checkout is not available in this build",
    }),
  ).toBeInTheDocument();
  await expect(container).toHaveNoA11yViolations();
});

it("renders the plugin's page when one fills the slot", async () => {
  renderFilled(async () => ({ default: () => <p>Redirecting to Stripe</p> }));
  expect(await screen.findByText("Redirecting to Stripe")).toBeInTheDocument();
  expect(screen.queryByText(/not available/)).not.toBeInTheDocument();
});

it("shows a skeleton, not the fallback, while the plugin loads", () => {
  renderFilled(() => new Promise(() => undefined));
  expect(screen.getByTestId(STATE_TEST_IDS.loading)).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent(
    "Loading custom plan checkout",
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
  expect(alert).toHaveTextContent("Custom plan checkout could not be loaded");
  expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  await expect(container).toHaveNoA11yViolations();
});
