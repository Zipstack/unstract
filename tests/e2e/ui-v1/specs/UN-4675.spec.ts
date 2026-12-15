/**
 * UN-4675 spreadsheet preview, on the document viewer's development-only
 * gallery (`/:orgName/v1-demo-viewer`). The gallery builds a two-sheet xlsx
 * in the browser and hands it to the viewer, so the real worker and SheetJS
 * parse it: no fixture files, no seeded data.
 *
 *   - The workbook opens with Excel's formatting, cut short at 10,000 rows,
 *     and "Load all rows" reads the rest.
 *   - Sheets switch by tab.
 *   - Scrolling through the rows stays smooth while the worker sends blocks.
 */

import {
  GALLERY_IDS,
  SPREADSHEET_ROWS,
  SPREADSHEET_SHEETS,
  VIEWER_GALLERY_ROUTE,
  VIEWER_GALLERY_TEST_ID_PREFIX,
} from "../contract/viewer-gallery.ts";
import { DIST, expect, test } from "../fixtures/index.ts";

/** As P1-T21: 30 fps median and no visible pause at p95, headless Chromium. */
const MEDIAN_FRAME_MS = 34;
const P95_FRAME_MS = 100;
const SCROLL_FRAMES = 240;
const SCROLL_STEP_PX = 120;

const [INVOICES, SUMMARY] = SPREADSHEET_SHEETS;
// The header row, then one row per invoice.
const TOTAL_ROWS = SPREADSHEET_ROWS + 1;

test.describe("UN-4675 spreadsheet preview", { tag: DIST.all }, () => {
  test.beforeEach(async ({ page, app }) => {
    await app.goto(VIEWER_GALLERY_ROUTE);
    await expect(page.getByTestId("v1-demo-viewer")).toBeVisible();
  });

  const section = (page: import("@playwright/test").Page) =>
    page.getByTestId(
      `${VIEWER_GALLERY_TEST_ID_PREFIX}${GALLERY_IDS.spreadsheet}`,
    );

  test("opens formatted, cut short, and loads the rest on request", async ({
    page,
  }) => {
    const entry = section(page);
    await entry.scrollIntoViewIfNeeded();
    const table = entry.getByRole("table", { name: INVOICES });
    await expect(table).toBeVisible();
    await expect(
      table.getByRole("cell", { name: "INV-1", exact: true }),
    ).toBeVisible();
    // Formatted as Excel shows them, not as raw numbers.
    await expect(table.getByRole("cell", { name: "$100.00" })).toBeVisible();
    await expect(table.getByRole("cell", { name: "25%" })).toBeVisible();
    await expect(table.getByRole("cell", { name: "2023-03-15" })).toBeVisible();
    await expect(table).toHaveAttribute("aria-rowcount", "10000");

    await expect(
      entry.getByText(
        `Showing the first 10,000 of ${TOTAL_ROWS.toLocaleString("en-US")} rows`,
      ),
    ).toBeVisible();
    await entry.getByRole("button", { name: "Load all rows" }).click();
    await expect(entry.getByText(/Showing the first/)).toBeHidden({
      timeout: 30_000,
    });
    await expect(table).toHaveAttribute("aria-rowcount", String(TOTAL_ROWS));

    const body = entry.getByRole("region", { name: `Sheet ${INVOICES}` });
    await body.evaluate((element) => {
      element.scrollTop = element.scrollHeight;
    });
    await expect(
      table.getByRole("cell", { name: `INV-${SPREADSHEET_ROWS}`, exact: true }),
    ).toBeVisible();
  });

  test("switches sheets by tab", async ({ page }) => {
    const entry = section(page);
    await entry.scrollIntoViewIfNeeded();
    await expect(entry.getByRole("table", { name: INVOICES })).toBeVisible();
    await entry.getByRole("tab", { name: SUMMARY }).click();
    const summary = entry.getByRole("table", { name: SUMMARY });
    await expect(summary.getByRole("cell", { name: "Total" })).toBeVisible();
    await expect(
      summary.getByRole("cell", { name: String(SPREADSHEET_ROWS) }),
    ).toBeVisible();
  });

  test("scrolls smoothly while rows arrive from the worker", async ({
    page,
  }) => {
    const entry = section(page);
    await entry.scrollIntoViewIfNeeded();
    await expect(entry.getByRole("table", { name: INVOICES })).toBeVisible();
    const body = entry.getByRole("region", { name: `Sheet ${INVOICES}` });
    const frames = await body.evaluate(
      (element, { count, step }) =>
        new Promise<number[]>((resolve) => {
          const times: number[] = [];
          let last = performance.now();
          const tick = (now: number) => {
            times.push(now - last);
            last = now;
            element.scrollTop += step;
            element.scrollLeft += step / 20;
            if (times.length < count) {
              requestAnimationFrame(tick);
            } else {
              resolve(times.slice(1));
            }
          };
          requestAnimationFrame(tick);
        }),
      { count: SCROLL_FRAMES, step: SCROLL_STEP_PX },
    );
    const sorted = [...frames].sort((a, b) => a - b);
    const at = (q: number) =>
      sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))];
    test.info().annotations.push({
      type: "scroll",
      description: `${frames.length} frames, median ${at(0.5).toFixed(1)} ms, p95 ${at(0.95).toFixed(1)} ms`,
    });
    expect(at(0.5)).toBeLessThanOrEqual(MEDIAN_FRAME_MS);
    expect(at(0.95)).toBeLessThanOrEqual(P95_FRAME_MS);
    // The rows in view are filled in once the scroll stops: it ends near
    // row 1,200 (240 frames of 120 px over 24 px rows).
    await expect(
      entry.getByRole("cell", { name: /^INV-1\d{3}$/ }).first(),
    ).toBeVisible();
  });
});
