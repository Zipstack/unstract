import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { type StatDelta, StatTile } from "./StatTile";

function renderDelta(delta: StatDelta) {
  const { container } = render(
    <StatTile label="Runs" value="10" delta={delta} />,
  );
  return container.querySelector(
    '[data-slot="stat-tile-delta"]',
  ) as HTMLElement;
}

describe("StatTile", () => {
  it("shows label, value and caption", () => {
    render(
      <StatTile
        label="Pages processed"
        value="48,210"
        caption="vs last 7 days"
      />,
    );
    expect(screen.getByText("Pages processed")).toBeInTheDocument();
    expect(screen.getByText("48,210")).toHaveClass("ui:tabular-nums");
    expect(screen.getByText("vs last 7 days")).toBeInTheDocument();
  });

  it.each([
    ["up", "Up 12%"],
    ["down", "Down 12%"],
    ["flat", "No change, 12%"],
  ] as const)("states the %s direction in text", (direction, text) => {
    const delta = renderDelta({ value: "12%", direction });
    expect(delta).toHaveTextContent(text);
    expect(delta.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });

  it.each([
    [{ direction: "up", good: "up" }, "ui:text-success"],
    [{ direction: "down", good: "down" }, "ui:text-success"],
    [{ direction: "up", good: "down" }, "ui:text-destructive"],
    [{ direction: "down", good: "up" }, "ui:text-destructive"],
    [{ direction: "flat", good: "up" }, "ui:text-muted-foreground"],
    [{ direction: "up" }, "ui:text-muted-foreground"],
  ] as const)("colours the %o arrow as %s", (tone, className) => {
    const delta = renderDelta({ value: "1", ...tone });
    expect(delta.querySelector("svg")).toHaveClass(className);
    expect(delta).toHaveClass("ui:text-foreground");
  });

  it("leaves out the delta and caption when not given", () => {
    const { container } = render(<StatTile label="Connectors" value="9" />);
    expect(container.querySelector('[data-slot="stat-tile-delta"]')).toBeNull();
    expect(container.firstElementChild?.childElementCount).toBe(2);
  });
});
