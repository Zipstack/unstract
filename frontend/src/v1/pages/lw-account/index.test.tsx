import { render, screen } from "@testing-library/react";
import {
  buildRegistry,
  makeSlot,
  type PluginManifest,
  PluginProvider,
} from "@v1/lib/plugins";
import { expect, it, vi } from "vitest";
import { LlmWhispererAccountPage } from "./index";

type Filler = NonNullable<
  NonNullable<PluginManifest["slots"]>["page.lw-account"]
>;

/** The page inside a provider whose `page.lw-account` slot is `load`. */
function renderFilled(load: Filler) {
  const manifest: PluginManifest = {
    id: "llm-whisperer",
    distributions: ["cloud"],
    slots: { "page.lw-account": load },
  };
  const slot = makeSlot(buildRegistry([manifest], "cloud"), vi.fn());
  return render(
    <PluginProvider slot={slot}>
      <LlmWhispererAccountPage />
    </PluginProvider>,
  );
}

it("says My Account is not available when no plugin fills the page", async () => {
  const { container } = render(<LlmWhispererAccountPage />);
  expect(screen.getByRole("status")).toHaveTextContent(
    "My Account is not available in this build.",
  );
  await expect(container).toHaveNoA11yViolations();
});

it("renders the plugin's page when one fills the slot", async () => {
  renderFilled(async () => ({ default: () => <p>Plan and pricing</p> }));
  expect(await screen.findByText("Plan and pricing")).toBeInTheDocument();
  expect(screen.queryByText(/not available/)).not.toBeInTheDocument();
});

it("shows a skeleton, not the fallback, while the plugin loads", () => {
  const { container } = renderFilled(() => new Promise(() => undefined));
  expect(screen.getByRole("status")).toHaveTextContent("Loading My Account");
  expect(
    container.querySelector('[data-slot="skeleton-block"]'),
  ).toBeInTheDocument();
  expect(screen.queryByText(/not available/)).not.toBeInTheDocument();
});

it("shows an error with a reload when the plugin fails to load", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  renderFilled(() => Promise.reject(new Error("chunk gone")));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "My Account could not be loaded.",
  );
  expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
});
