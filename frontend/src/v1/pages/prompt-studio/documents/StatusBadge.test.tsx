import { screen } from "@testing-library/react";
import { renderV1 } from "@v1/test";
import { expect, it } from "vitest";
import type { DocumentState } from "./documentFacts";
import { StatusBadge } from "./StatusBadge";

it.each<[DocumentState, string, string]>([
  ["parsed", "Parsed", "done"],
  ["pending", "Pending", "not-started"],
  ["processing", "Processing", "waiting"],
  ["failed", "Failed", "failed"],
])("shows %s as the %s status chip", (state, label, tone) => {
  renderV1(<StatusBadge state={state} />);
  expect(
    screen.getByText(label).closest("[data-slot='status-chip']"),
  ).toHaveAttribute("data-tone", tone);
});
