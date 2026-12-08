/**
 * P2-T10 global search (UN-4278), on its development-only demo page
 * (`/:orgName/v1-demo-search`, registered in the E2E image like the other
 * demo pages) until the app shell mounts the panel. The page runs the real
 * search API; its stand-in resolver opens workflows and Prompt Studio
 * projects back on the page (`?opened=<page>:<id>`), so opening a row is
 * observable before any v1 detail page exists.
 *
 * Driven by keyboard only: ⌘K / Ctrl+K and "/" open, typing searches, the
 * arrows move, Enter opens, Escape closes. The searched workflow is seeded
 * with a unique name, so it is the only match.
 */

import { randomUUID } from "node:crypto";
import type { Page } from "@playwright/test";
import { DIST, expect, test } from "../fixtures/index.ts";

const ROUTE = "v1-demo-search";

const dialog = (page: Page) => page.getByRole("dialog", { name: "Search" });
const searchBox = (page: Page) =>
  dialog(page).getByRole("combobox", { name: "Search" });
/** The visible state below the search box; a hidden announcer repeats it. */
const shownState = (page: Page) =>
  dialog(page).locator('[data-slot="command-empty"]');

test.describe("P2-T10 global search", { tag: DIST.all }, () => {
  test.beforeEach(async ({ page, app }) => {
    await app.goto(ROUTE);
    await expect(page.getByTestId("v1-demo-search")).toBeVisible();
  });

  test("opens with ⌘K / Ctrl+K, finds a seeded workflow and opens it with Enter", async ({
    page,
    seed,
  }) => {
    const name = seed.name("search");
    const workflow = await seed.create<{ id: string }>("workflow/", {
      workflow_name: name,
    });

    await page.keyboard.press("ControlOrMeta+k");
    await expect(dialog(page)).toBeVisible();
    await expect(searchBox(page)).toBeFocused();

    await page.keyboard.type(name);
    const row = dialog(page).getByRole("option", { name: new RegExp(name) });
    await expect(row).toBeVisible();
    // Then for the full name's answer, where it is the only row: a prefix
    // typed on the way can list other rows in the shared org, and Down would
    // land on one of them.
    await expect(dialog(page).getByRole("option")).toHaveCount(1);
    await expect(row).not.toHaveAttribute("aria-disabled", "true");

    // The only row: Down wraps onto it, and the search box points at it.
    await page.keyboard.press("ArrowDown");
    const rowId = await row.getAttribute("id");
    await expect(searchBox(page)).toHaveAttribute(
      "aria-activedescendant",
      rowId ?? "",
    );

    await page.keyboard.press("Enter");
    await expect(dialog(page)).toBeHidden();
    await expect(page).toHaveURL(
      new RegExp(`/${ROUTE}\\?opened=UN05%3A${workflow.id}$`),
    );
    await expect(page.getByTestId("v1-demo-search-opened")).toHaveText(
      `Opened UN05:${workflow.id}`,
    );
  });

  test('opens with "/", says what it covers, then that nothing matches; Escape closes', async ({
    page,
  }) => {
    const trigger = page.getByRole("button", { name: "Search", exact: true });
    await trigger.focus();
    await page.keyboard.press("/");
    await expect(dialog(page)).toBeVisible();
    await expect(shownState(page)).toHaveText(
      "Search projects, workflows, deployments, adapters and connectors you can open.",
    );

    // Matches nothing anyone could have created.
    const query = `zzqx${randomUUID().slice(0, 8)}`;
    await page.keyboard.type(query);
    await expect(shownState(page)).toContainText(`Nothing matches “${query}”`);
    await expect(dialog(page).getByRole("option")).toHaveCount(0);

    await page.keyboard.press("Escape");
    await expect(dialog(page)).toBeHidden();
    await expect(trigger).toBeFocused();
  });
});
