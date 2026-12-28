import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { KeyValueList } from "./KeyValueList";

it("renders each item as a term and its definition, in order", () => {
  const { container } = render(
    <KeyValueList
      items={[
        { label: "Workflow", value: "invoice-etl" },
        { label: "Owner", value: <strong>Finance</strong> },
      ]}
    />,
  );
  const list = container.querySelector("dl") as HTMLElement;
  expect(
    Array.from(list.children, (node) => [node.tagName, node.textContent]),
  ).toEqual([
    ["DT", "Workflow"],
    ["DD", "invoice-etl"],
    ["DT", "Owner"],
    ["DD", "Finance"],
  ]);
  expect(screen.getByText("Finance").tagName).toBe("STRONG");
});

it("lets a long value wrap inside its column", () => {
  render(<KeyValueList items={[{ label: "Endpoint", value: "/a/b/c" }]} />);
  expect(screen.getByText("/a/b/c")).toHaveClass(
    "ui:min-w-0",
    "ui:wrap-anywhere",
  );
});
