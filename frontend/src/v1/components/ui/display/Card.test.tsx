import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Card, CardFooter, CardHeader, CardSection } from "./Card";

describe("Card", () => {
  it("is a section named by its header title", () => {
    render(
      <Card>
        <CardHeader
          title="Invoice extraction"
          description="API deployment"
          actions={<button type="button">Open</button>}
        />
        <CardSection>Body</CardSection>
        <CardFooter>Footer</CardFooter>
      </Card>,
    );
    const region = screen.getByRole("region", { name: "Invoice extraction" });
    expect(region.tagName).toBe("SECTION");
    expect(
      screen.getByRole("heading", { level: 3, name: "Invoice extraction" }),
    ).toBeInTheDocument();
    expect(region).toHaveTextContent("API deployment");
    expect(screen.getByRole("button", { name: "Open" })).toBeInTheDocument();
  });

  it("takes the heading level from the header", () => {
    render(
      <Card>
        <CardHeader title="Usage" level={2} />
      </Card>,
    );
    expect(
      screen.getByRole("heading", { level: 2, name: "Usage" }),
    ).toBeInTheDocument();
  });

  it("is a plain div without a header", () => {
    const { container } = render(
      <Card>
        <CardSection>Body</CardSection>
      </Card>,
    );
    const card = container.firstElementChild as HTMLElement;
    expect(card.tagName).toBe("DIV");
    expect(card).not.toHaveAttribute("aria-labelledby");
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("passes props and classes through", () => {
    const { container } = render(
      <Card className="ui:w-80" data-testid="card">
        <CardSection className="ui:p-4">Body</CardSection>
      </Card>,
    );
    expect(screen.getByTestId("card")).toHaveClass("ui:w-80", "ui:bg-card");
    expect(container.querySelector('[data-slot="card-section"]')).toHaveClass(
      "ui:p-4",
    );
  });
});
