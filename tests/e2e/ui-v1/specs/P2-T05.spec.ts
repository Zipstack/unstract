/**
 * P2-T05 profile flows, on the real API: add, test, edit and delete one
 * adapter and one connector, and the OAuth sign-in round trip against a
 * stubbed provider. The flows are mounted on the development-only
 * `/<org>/v1-demo/profiles` page, one resource list per kind, until the
 * settings list pages register.
 *
 * The adapter is an OCR profile: the backend makes a user's first LLM,
 * embedding, vector DB or text extractor their default, and refuses to
 * delete a default, so only OCR can be added and removed in any org.
 *
 * Credentials are fake, so Test connection fails with the provider's cause;
 * that is the failure path. Saving without a passing test is allowed.
 */

import type { APIRequestContext, Locator, Page } from "@playwright/test";
import {
  DIST,
  expect,
  type Seed,
  type Session,
  test,
} from "../fixtures/index.ts";

const ROUTE = "v1-demo/profiles";
// A provider call that cannot connect can take a while to give up.
const TEST_TIMEOUT = 90_000;

function list(page: Page, title: string): Locator {
  return page.getByTestId("profile-list").filter({
    has: page.getByRole("heading", { level: 2, name: title, exact: true }),
  });
}

async function rowAction(
  page: Page,
  section: Locator,
  name: string,
  action: "Edit" | "Delete",
): Promise<void> {
  await section.getByRole("button", { name: `Actions for ${name}` }).click();
  await page.getByRole("menuitem", { name: action }).click();
}

/** Deletes rows a failed run left behind, so the shared org stays clean. */
async function sweep(
  api: APIRequestContext,
  session: Session,
  seed: Seed,
  resource: "adapter" | "connector",
  prefix: string,
  nameField: "adapter_name" | "connector_name",
): Promise<void> {
  const res = await api.get(`${seed.prefix}/${resource}/`);
  if (!res.ok()) {
    return;
  }
  const rows = (await res.json()) as Record<string, string>[];
  for (const row of rows.filter((r) => r[nameField]?.startsWith(prefix))) {
    await api.delete(`${seed.prefix}/${resource}/${row.id}/`, {
      headers: await session.csrfHeaders(),
    });
  }
}

test.describe("P2-T05 profile flows", { tag: DIST.all }, () => {
  test("adds, tests, edits and deletes an adapter", async ({
    page,
    app,
    session,
    seed,
  }) => {
    test.setTimeout(3 * TEST_TIMEOUT);
    const name = seed.name("ocr");
    const renamed = `${name}-edited`;
    try {
      await app.goto(ROUTE);
      const section = list(page, "OCR");
      // An empty list offers New in its empty state too; the bar's comes first.
      await section
        .getByRole("button", { name: "New OCR profile" })
        .first()
        .click();

      const dialog = page.getByRole("dialog");
      await expect(
        dialog.getByText("Step 1 of 2 · choose a provider"),
      ).toBeVisible();
      await dialog
        .getByRole("searchbox", { name: "Search providers" })
        .fill("document");
      await dialog.getByRole("button", { name: /Google Document AI/ }).click();

      await dialog.getByLabel(/^Name/).fill(name);
      await dialog
        .getByLabel(/^URL/)
        .fill(
          "https://us-documentai.googleapis.com/v1/projects/e2e/locations/us/processors/e2e:process",
        );
      await dialog
        .getByLabel(/^Google Service Account/)
        .fill('{"type":"service_account"}');

      await dialog.getByRole("button", { name: "Test connection" }).click();
      await expect(dialog.getByTestId("test-result")).toHaveText(
        /Connection failed/,
        {
          timeout: TEST_TIMEOUT,
        },
      );

      await dialog.getByRole("button", { name: "Save OCR profile" }).click();
      await expect(dialog).toBeHidden();
      const row = section.getByRole("row", { name: new RegExp(name) });
      await expect(row).toBeVisible();
      await expect(row.getByText("Never tested")).toBeVisible();

      await rowAction(page, section, name, "Edit");
      await expect(dialog.getByText(`Edit ${name}`)).toBeVisible();
      await expect(dialog.getByLabel(/^Name/)).toHaveValue(name);
      await dialog.getByLabel(/^Name/).fill(renamed);
      await dialog.getByRole("button", { name: "Save changes" }).click();
      await expect(dialog).toBeHidden();
      await expect(
        section.getByRole("row", { name: new RegExp(renamed) }),
      ).toBeVisible();

      await rowAction(page, section, renamed, "Delete");
      const confirm = page.getByRole("alertdialog");
      await expect(confirm.getByText(`Delete “${renamed}”?`)).toBeVisible();
      await confirm.getByRole("button", { name: "Delete OCR profile" }).click();
      await expect(
        section.getByRole("row", { name: new RegExp(renamed) }),
      ).toHaveCount(0);
    } finally {
      await sweep(session.api, session, seed, "adapter", name, "adapter_name");
    }
  });

  test("adds, tests, edits and deletes a connector", async ({
    page,
    app,
    session,
    seed,
  }) => {
    test.setTimeout(3 * TEST_TIMEOUT);
    const name = seed.name("minio");
    const renamed = `${name}-edited`;
    try {
      await app.goto(ROUTE);
      const section = list(page, "Connectors");
      await section
        .getByRole("button", { name: "New connector" })
        .first()
        .click();

      const dialog = page.getByRole("dialog");
      await dialog
        .getByRole("searchbox", { name: "Search providers" })
        .fill("minio");
      await dialog.getByRole("button", { name: /S3 \/ MinIO/ }).click();

      await dialog.getByLabel(/^Name of the connector/).fill(name);
      await dialog.getByLabel(/^Key/).fill("e2e-key");
      await dialog.getByLabel(/^Secret/).fill("e2e-secret");
      // Public endpoints, so a destination guard accepts them; the fake keys fail.
      await dialog.getByLabel(/^Endpoint URL/).fill("https://s3.amazonaws.com");
      await dialog.getByLabel(/^Bucket Name/).fill("e2e-bucket");

      await dialog.getByRole("button", { name: "Test connection" }).click();
      await expect(dialog.getByTestId("test-result")).toHaveText(
        /Connection failed/,
        {
          timeout: TEST_TIMEOUT,
        },
      );

      await dialog.getByRole("button", { name: "Save connector" }).click();
      await expect(dialog).toBeHidden();
      await expect(
        section.getByRole("row", { name: new RegExp(name) }),
      ).toBeVisible();

      await rowAction(page, section, name, "Edit");
      await expect(dialog.getByLabel(/^Bucket Name/)).toHaveValue("e2e-bucket");
      await dialog.getByLabel(/^Name of the connector/).fill(renamed);
      await dialog.getByRole("button", { name: "Save changes" }).click();
      await expect(dialog).toBeHidden();
      await expect(
        section.getByRole("row", { name: new RegExp(renamed) }),
      ).toBeVisible();

      await rowAction(page, section, renamed, "Delete");
      const confirm = page.getByRole("alertdialog");
      await confirm.getByRole("button", { name: "Delete connector" }).click();
      await expect(
        section.getByRole("row", { name: new RegExp(renamed) }),
      ).toHaveCount(0);
    } finally {
      await sweep(
        session.api,
        session,
        seed,
        "connector",
        name,
        "connector_name",
      );
    }
  });

  test("signs in to an OAuth connector through the popup and tests with the key", async ({
    page,
    app,
    seed,
  }) => {
    test.setTimeout(2 * TEST_TIMEOUT);
    const cacheKey = "e2e-oauth-key";
    // The provider is stubbed: the cache key, and a login page that reports
    // success the way v0's /oauth-status page does.
    await page
      .context()
      .route("**/api/v1/oauth/cache-key/google-oauth2", (route) =>
        route.fulfill({ json: { cache_key: cacheKey } }),
      );
    await page
      .context()
      .route("**/api/v1/oauth/login/google-oauth2**", (route) =>
        route.fulfill({
          contentType: "text/html",
          body: `<!doctype html><script>
          const id = sessionStorage.getItem("oauth-current-connector");
          localStorage.setItem("oauth-status-" + id, "success");
          window.close();
        </script>`,
        }),
      );

    await app.goto(ROUTE);
    const section = list(page, "Connectors");
    await section
      .getByRole("button", { name: "New connector" })
      .first()
      .click();
    const dialog = page.getByRole("dialog");
    await dialog
      .getByRole("searchbox", { name: "Search providers" })
      .fill("drive");
    await dialog.getByRole("button", { name: /Google Drive/ }).click();
    await dialog.getByLabel(/^Name of the connector/).fill(seed.name("gdrive"));

    // Nothing can be tested before signing in.
    await expect(
      dialog.getByRole("button", { name: "Test connection" }),
    ).toBeDisabled();

    const login = page
      .context()
      .waitForEvent("request", (req) =>
        req.url().includes("/api/v1/oauth/login/google-oauth2"),
      );
    await dialog.getByRole("button", { name: "Sign in with Google" }).click();
    expect((await login).url()).toContain(`oauth-key=${cacheKey}`);
    await expect(dialog.getByText("Signed in with Google")).toBeVisible();

    const testCall = page.waitForRequest(
      (req) =>
        req.method() === "POST" && req.url().endsWith("/test_connectors/"),
    );
    await dialog.getByRole("button", { name: "Test connection" }).click();
    const body = (await testCall).postDataJSON() as {
      connector_metadata: Record<string, unknown>;
    };
    expect(body.connector_metadata["oauth-key"]).toBe(cacheKey);

    // The dialog cannot close while the test runs; the stub's key fails it.
    await expect(dialog.getByTestId("test-result")).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
    // The form was changed, so closing asks first.
    await page.keyboard.press("Escape");
    const discard = page
      .getByRole("alertdialog", { name: "Discard your changes?" })
      .getByRole("button", { name: "Discard" });
    // A click in the confirm's first 400 ms is ignored; retry until it lands.
    await expect(async () => {
      await discard.click();
      await expect(dialog).toBeHidden({ timeout: 1000 });
    }).toPass();
  });
});
