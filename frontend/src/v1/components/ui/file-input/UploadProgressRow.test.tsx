import { screen } from "@testing-library/react";
import { renderV1 } from "@v1/test";
import { describe, expect, it } from "vitest";
import { UploadProgressRow } from "./UploadProgressRow";

const renderRow = (progress: number | null) =>
  renderV1(
    <UploadProgressRow name="scan.pdf" size={2048} progress={progress} />,
  ).container.querySelector("[data-slot=upload-progress-row]");

describe("UploadProgressRow percentage", () => {
  it.each([
    [42.6, "43% · 2 KB"],
    [140, "100% · 2 KB"],
    [-10, "0% · 2 KB"],
  ])("progress %d reads %s", (progress, text) => {
    renderRow(progress);
    // Exact match: "0% · 2 KB" is also a substring of "-10% · 2 KB".
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it.each([
    ["unknown", null],
    ["not a number", Number.NaN],
  ])("leaves the percentage out and the bar indeterminate when progress is %s", (_label, progress) => {
    const row = renderRow(progress);
    expect(row).toHaveTextContent("2 KB");
    expect(row).not.toHaveTextContent("%");
    expect(
      screen.getByRole("progressbar", { name: "Uploading scan.pdf" }),
    ).not.toHaveAttribute("aria-valuenow");
  });
});
