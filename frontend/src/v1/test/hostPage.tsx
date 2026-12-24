import { render, screen } from "@testing-library/react";
import {
  buildRegistry,
  makeSlot,
  type PluginManifest,
  PluginProvider,
  type SlotId,
} from "@v1/lib/plugins";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import type { ComponentType, ReactNode } from "react";
import { expect, it, vi } from "vitest";

export type PageSlotId = Extract<SlotId, `page.${string}`>;

export type PageFiller<K extends PageSlotId> = NonNullable<
  NonNullable<PluginManifest["slots"]>[K]
>;

/**
 * A host page: it renders `slot`, which a plugin fills with the whole page.
 * `feature` is how the page names itself mid-sentence ("custom plan
 * checkout"); `filledText` is what the stand-in filler renders.
 */
export type HostPage<K extends PageSlotId> = Readonly<{
  Page: ComponentType;
  slot: K;
  feature: string;
  filledText: string;
}>;

/** Renders the page with one plugin filling its slot through `load`. */
export function renderHostPage<K extends PageSlotId>(
  { Page, slot }: HostPage<K>,
  load: PageFiller<K>,
  wrap: (ui: ReactNode) => ReactNode = (ui) => ui,
) {
  const manifest: PluginManifest = {
    id: "llm-whisperer",
    distributions: ["cloud"],
    slots: { [slot]: load },
  };
  const registry = makeSlot(buildRegistry([manifest], "cloud"), vi.fn());
  return render(
    <PluginProvider slot={registry}>{wrap(<Page />)}</PluginProvider>,
  );
}

const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** Registers the cases every host page must pass: unfilled, filled, loading, failed. */
export function itHostsPluginPage<K extends PageSlotId>(
  page: HostPage<K>,
): void {
  const { Page, feature, filledText } = page;

  it(`says ${feature} is not available when no plugin fills the page`, async () => {
    const { container } = render(<Page />);
    expect(screen.getByTestId(STATE_TEST_IDS.empty)).toBeInTheDocument();
    expect(
      screen.getByRole("heading", {
        name: `${sentence(feature)} is not available in this build`,
      }),
    ).toBeInTheDocument();
    await expect(container).toHaveNoA11yViolations();
  });

  it("renders the plugin's page when one fills the slot", async () => {
    renderHostPage(page, async () => ({ default: () => <p>{filledText}</p> }));
    expect(await screen.findByText(filledText)).toBeInTheDocument();
    expect(screen.queryByText(/not available/)).not.toBeInTheDocument();
  });

  it("shows a skeleton, not the fallback, while the plugin loads", () => {
    renderHostPage(page, () => new Promise(() => undefined));
    expect(screen.getByTestId(STATE_TEST_IDS.loading)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(`Loading ${feature}`);
    expect(screen.queryByText(/not available/)).not.toBeInTheDocument();
  });

  it("shows an error with a reload when the plugin fails to load", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { container } = renderHostPage(page, () =>
      Promise.reject(new Error("chunk gone")),
    );
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveAttribute("data-testid", STATE_TEST_IDS.error);
    expect(alert).toHaveTextContent(`${sentence(feature)} could not be loaded`);
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
    await expect(container).toHaveNoA11yViolations();
  });
}
