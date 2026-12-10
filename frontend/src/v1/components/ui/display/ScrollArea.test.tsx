import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ScrollArea, type ScrollAreaProps } from "./ScrollArea";

function scrollbars(container: HTMLElement) {
  return Array.from(
    container.querySelectorAll('[data-slot="scroll-area-scrollbar"]'),
    (bar) => bar.getAttribute("data-orientation"),
  );
}

function renderArea(props: Partial<ScrollAreaProps> = {}) {
  return render(
    // `always` mounts the scrollbars without real overflow, which the test DOM has none of.
    <ScrollArea label="Recent files" type="always" {...props}>
      <p>Content</p>
    </ScrollArea>,
  );
}

describe("ScrollArea", () => {
  it("is a named region the keyboard can reach", async () => {
    render(
      <>
        <button type="button">Before</button>
        <ScrollArea label="Recent files">
          <p>Content</p>
        </ScrollArea>
      </>,
    );
    await userEvent.tab();
    await userEvent.tab();
    const region = screen.getByRole("region", { name: "Recent files" });
    expect(region).toHaveFocus();
    expect(region).toHaveTextContent("Content");
  });

  it.each([
    [undefined, ["vertical"]],
    ["vertical", ["vertical"]],
    ["horizontal", ["horizontal"]],
    ["both", ["vertical", "horizontal"]],
  ] as const)("orientation %s shows %o scrollbars", (orientation, bars) => {
    const { container } = renderArea({ orientation });
    expect(scrollbars(container)).toEqual(bars);
  });

  it("puts className on the root", () => {
    const { container } = renderArea({ className: "ui:h-28" });
    expect(container.firstElementChild).toHaveClass(
      "ui:h-28",
      "ui:overflow-hidden",
    );
  });
});
