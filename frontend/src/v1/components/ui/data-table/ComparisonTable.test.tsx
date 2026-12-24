import { screen, within } from "@testing-library/react";
import { renderV1 } from "@v1/test";
import { expect, it } from "vitest";
import { ComparisonTable } from "./ComparisonTable";

const columns = [
  { id: "a", header: "Plan A" },
  { id: "b", header: "Plan B" },
];
const rows = [
  { label: "Cost", emphasis: true, cells: { a: "$1", b: "$5" } },
  { label: "Tables", cells: { a: "No", b: "Yes" } },
];

it("puts a column per item and a row header per feature, named by its caption", async () => {
  const { container } = renderV1(
    <ComparisonTable
      caption="Plans"
      scrollLabel="Plans comparison, scrollable"
      cornerLabel="Name"
      columns={columns}
      rows={rows}
    />,
  );
  const table = screen.getByRole("table", { name: "Plans" });
  expect(
    within(table)
      .getAllByRole("columnheader")
      .map((header) => header.textContent),
  ).toEqual(["Name", "Plan A", "Plan B"]);
  expect(
    within(table)
      .getAllByRole("rowheader")
      .map((header) => header.textContent),
  ).toEqual(["Cost", "Tables"]);
  const cost = screen.getByRole("rowheader", { name: "Cost" }).closest("tr");
  expect(
    within(cost as HTMLElement)
      .getAllByRole("cell")
      .map((cell) => cell.textContent),
  ).toEqual(["$1", "$5"]);
  expect(
    screen.getByRole("region", { name: "Plans comparison, scrollable" }),
  ).toContainElement(table);
  await expect(container).toHaveNoA11yViolations();
});
