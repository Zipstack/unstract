/**
 * P2-T10 global search, from the app shell's top bar, on P0-T03's
 * demo page (`/:orgName/v1-demo`, registered in the E2E image), against the
 * real search API.
 *
 * The shell passes the registry's own resolver, and no v1 page is declared
 * yet, so every result is shown greyed out ("Can't be opened yet") and Enter
 * opens nothing. Opening a row is covered by the panel's unit tests. This
 * flips once PAGES declares the workflow page (app/registry/entries.ts).
 *
 * Driven by keyboard only: ⌘K / Ctrl+K and "/" open, typing searches, Enter
 * does nothing on a greyed row, Escape closes. The searched workflow is
 * seeded with a unique name, so it is the only match.
 */

import { randomUUID } from "node:crypto";
import type { Page } from "@playwright/test";
import { V1_ROOT_SELECTOR } from "../contract/v1-ui.ts";
import { DIST, expect, test } from "../fixtures/index.ts";

const ROUTE = "v1-demo";

const dialog = (page: Page) => page.getByRole("dialog", { name: "Search" });
const searchBox = (page: Page) =>
  dialog(page).getByRole("combobox", { name: "Search" });
/** The visible state below the search box; a hidden announcer repeats it. */
const shownState = (page: Page) =>
  dialog(page).locator('[data-slot="command-empty"]');
const trigger = (page: Page) =>
  page.getByRole("banner").getByRole("button", { name: "Search", exact: true });

test.describe("P2-T10 global search", { tag: DIST.all }, () => {
  test.beforeEach(async ({ page, app }) => {
    await app.goto(ROUTE);
    await expect(page.locator(V1_ROOT_SELECTOR)).toBeVisible();
    await expect(trigger(page)).toBeVisible();
  });

  test("⌘K / Ctrl+K opens one panel, which finds a seeded workflow it cannot open yet", async ({
    page,
    seed,
  }) => {
    const name = seed.name("search");
    await seed.create<{ id: string }>("workflow/", { workflow_name: name });
    const url = page.url();

    await page.keyboard.press("ControlOrMeta+k");
    // Strict mode fails this on a second panel: one keypress, one panel.
    await expect(dialog(page)).toBeVisible();
    await expect(searchBox(page)).toBeFocused();

    await page.keyboard.type(name);
    const row = dialog(page).getByRole("option", { name: new RegExp(name) });
    await expect(row).toBeVisible();
    await expect(row).toHaveAttribute("aria-disabled", "true");
    await expect(row).toContainText("Can't be opened yet");

    // No row can be opened, so Enter leaves the panel open where it was. The
    // next keystroke lands in the search box only after Enter was handled.
    await page.keyboard.press("Enter");
    await page.keyboard.type("!");
    await expect(searchBox(page)).toHaveValue(`${name}!`);
    await expect(page).toHaveURL(url);
  });

  test('opens with "/", says what it covers, then that nothing matches; Escape closes', async ({
    page,
  }) => {
    await trigger(page).focus();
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
    await expect(trigger(page)).toBeFocused();
  });
});
