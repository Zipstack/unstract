import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Separator } from "./Separator";

it("is decorative and horizontal by default", () => {
  const { container } = render(<Separator />);
  const rule = container.firstElementChild as HTMLElement;
  expect(rule).toHaveAttribute("role", "none");
  expect(rule).toHaveAttribute("data-orientation", "horizontal");
  expect(screen.queryByRole("separator")).toBeNull();
});

it("is announced when not decorative, with its orientation", () => {
  render(<Separator decorative={false} orientation="vertical" />);
  expect(screen.getByRole("separator")).toHaveAttribute(
    "aria-orientation",
    "vertical",
  );
});

it("merges a className", () => {
  const { container } = render(<Separator className="ui:my-2" />);
  expect(container.firstElementChild).toHaveClass("ui:my-2", "ui:bg-border");
});
