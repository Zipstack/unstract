/*
 * The components below take a closed props type, so a `data-testid` they do
 * not place by hand never reaches the DOM, and TypeScript does not flag it
 * (hyphenated JSX attributes are not checked against props). Each test proves
 * the id, and the ids derived from it, land on the element a Playwright
 * locator needs.
 */
import { screen } from "@testing-library/react";
import { renderV1 } from "@v1/test";
import { describe, expect, it, vi } from "vitest";
import { DataTable } from "./data-table/DataTable";
import {
  GALLERY_COLUMNS,
  galleryRows,
  rowActions,
  rowId,
  rowLabel,
} from "./data-table/data-table.gallery";
import { RowActionMenu } from "./menu/RowActionMenu";
import { Pagination } from "./navigation/Pagination";
import { Combobox } from "./select/Combobox";
import { MultiSelect } from "./select/MultiSelect";
import type { SelectOption } from "./select/options";
import { SegmentedControl } from "./select/SegmentedControl";
import { Select } from "./select/Select";

const OPTIONS: readonly SelectOption[] = [
  { value: "claude", label: "Claude" },
  { value: "gemma", label: "Gemma" },
];

const byId = (id: string) => screen.getByTestId(id);

describe("closed-props components place data-testid", () => {
  it("Select: the trigger, and each option", async () => {
    const { user } = renderV1(
      <Select options={OPTIONS} aria-label="Model" data-testid="model" />,
    );
    expect(byId("model")).toBe(
      screen.getByRole("combobox", { name: "Model", hidden: true }),
    );
    await user.click(byId("model"));
    expect(byId("model-option-gemma")).toBe(
      screen.getByRole("option", { name: "Gemma" }),
    );
  });

  it("Combobox: the frame, and each option", async () => {
    const { user } = renderV1(
      <Combobox options={OPTIONS} aria-label="Model" data-testid="model" />,
    );
    const input = screen.getByRole("combobox", { name: "Model" });
    expect(byId("model")).toBe(input.closest("[data-slot=combobox]"));
    await user.click(input);
    expect(byId("model-option-claude")).toBe(
      screen.getByRole("option", { name: "Claude" }),
    );
  });

  it("MultiSelect: the frame, each chip and each option", async () => {
    const { user } = renderV1(
      <MultiSelect
        options={OPTIONS}
        defaultValue={["gemma"]}
        aria-label="Models"
        data-testid="models"
      />,
    );
    const input = screen.getByRole("combobox", { name: "Models" });
    expect(byId("models")).toBe(input.closest("[data-slot=multi-select]"));
    expect(byId("models-chip-gemma").getAttribute("data-slot")).toBe("chip");
    await user.click(input);
    expect(byId("models-option-claude")).toBe(
      screen.getByRole("option", { name: "Claude" }),
    );
  });

  it("SegmentedControl: the group, and each item", () => {
    renderV1(
      <SegmentedControl
        options={[
          { value: "list", label: "List" },
          { value: "grid", label: "Grid" },
        ]}
        aria-label="View"
        data-testid="view"
      />,
    );
    expect(byId("view")).toBe(screen.getByRole("radiogroup", { name: "View" }));
    expect(byId("view-option-grid")).toBe(
      screen.getByRole("radio", { name: "Grid" }),
    );
  });

  it("Pagination: the landmark", () => {
    renderV1(
      <Pagination
        page={1}
        pageSize={10}
        total={30}
        onPageChange={vi.fn()}
        data-testid="pages"
      />,
    );
    expect(byId("pages")).toBe(
      screen.getByRole("navigation", { name: "Pagination" }),
    );
  });

  it("RowActionMenu: the kebab, the open menu and each item", async () => {
    const { user } = renderV1(
      <RowActionMenu
        label="Actions for invoice-parser"
        actions={[{ id: "edit", label: "Edit", onSelect: vi.fn() }]}
        data-testid="row-actions"
      />,
    );
    expect(byId("row-actions")).toBe(
      screen.getByRole("button", { name: "Actions for invoice-parser" }),
    );
    await user.click(byId("row-actions"));
    expect(byId("row-actions-menu")).toBe(screen.getByRole("menu"));
    expect(byId("row-actions-item-edit")).toBe(
      screen.getByRole("menuitem", { name: "Edit" }),
    );
  });

  it("DataTable: nothing without a prefix", () => {
    renderV1(
      <DataTable
        label="API deployments"
        columns={GALLERY_COLUMNS}
        rows={galleryRows(2)}
        getRowId={rowId}
        getRowLabel={rowLabel}
        selectable
        rowActions={rowActions}
      />,
    );
    expect(document.querySelector("[data-testid]")).toBeNull();
  });

  it("DataTable: the table, rows and row controls from testIdPrefix", async () => {
    const rows = galleryRows(2);
    const { user } = renderV1(
      <DataTable
        label="API deployments"
        columns={GALLERY_COLUMNS}
        rows={rows}
        getRowId={rowId}
        getRowLabel={rowLabel}
        selectable
        rowActions={rowActions}
        pagination={{ mode: "client" }}
        testIdPrefix="deployments"
      />,
    );
    const [first] = rows;
    expect(byId("deployments").getAttribute("data-slot")).toBe("data-table");
    expect(byId(`deployments-row-${first.id}`).tagName).toBe("TR");
    // Row and control ids do not share a prefix (FRONTEND_DEV_GUIDE, Naming).
    expect(
      document.querySelectorAll('[data-testid^="deployments-row-"]'),
    ).toHaveLength(rows.length);
    expect(byId(`deployments-select-${first.id}`)).toBe(
      screen.getByRole("checkbox", { name: `Select ${first.name}` }),
    );
    expect(byId("deployments-select-all")).toBe(
      screen.getByRole("checkbox", { name: "Select all rows on this page" }),
    );
    expect(byId("deployments-pagination")).toBe(
      screen.getByRole("navigation", { name: "API deployments pages" }),
    );
    await user.click(byId(`deployments-actions-${first.id}`));
    expect(byId(`deployments-actions-${first.id}-item-edit`)).toBe(
      screen.getByRole("menuitem", { name: "Edit" }),
    );
  });
});
