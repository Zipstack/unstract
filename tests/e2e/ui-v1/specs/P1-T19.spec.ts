/**
 * P1-T19 date and time, on the real API: a profile's modified day reads the
 * same in its list row and its drawer. Uses the development-only
 * `/<org>/v1-demo/profiles` page, like P2-T05.
 */

import { DIST, expect, test } from "../fixtures/index.ts";

const DAY = /^\d{1,2} [A-Z][a-z]{2} \d{4}$/;
const OCR_ID = "googledocumentai|1013f64b-ecc9-4e35-b986-aebd60fb55d7";

test.describe("P1-T19 date and time", { tag: DIST.all }, () => {
  // The list hides its Modified column on narrower screens.
  test.use({ viewport: { width: 1440, height: 900 } });

  test("a profile's modified day reads the same in the list and the drawer", async ({
    page,
    app,
    seed,
  }) => {
    const name = seed.name("dates");
    await seed.create("adapter/", {
      adapter_name: name,
      adapter_id: OCR_ID,
      adapter_type: "OCR",
      adapter_metadata: {
        adapter_name: name,
        url: "https://us-documentai.googleapis.com/v1/projects/e2e/locations/us/processors/e2e:process",
        credentials: '{"type":"service_account"}',
      },
    });

    await app.goto("v1-demo/profiles");
    const row = page.getByRole("row", { name: new RegExp(name) });
    const listed = row.getByRole("time");
    await expect(listed).toHaveText(DAY);
    const day = await listed.innerText();
    const instant = (await listed.getAttribute("datetime")) ?? "";

    await row.getByText(name).click();
    const modified = page
      .getByRole("dialog")
      .locator("dt", { hasText: "Modified" })
      .locator("+ dd time");
    await expect(modified).toHaveText(day);
    await expect(modified).toHaveAttribute("datetime", instant);
  });
});
