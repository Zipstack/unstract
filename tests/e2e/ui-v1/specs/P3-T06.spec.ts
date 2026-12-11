/**
 * P3-T06 Platform (UN17): the page's frame, General and Defaults, previewed
 * before P3-T09 registers the page.
 *
 * The notification interval is the organisation's, and the defaults are the
 * signed-in user's: each test that changes one puts the old value back
 * through the API, so the shared org is left as it was found.
 *
 * Admin only: the rig signs in no member, so the read-only view (P30) is
 * covered by the unit tests.
 */

import type { Page } from "@playwright/test";
import { DIST, expect, type Session, test } from "../fixtures/index.ts";
import {
  expectAccessible,
  expectFiveStates,
  forEachTheme,
} from "../helpers/index.ts";

const GENERAL = "settings/platform";
const DEFAULTS = "settings/platform/defaults";

type Candidate = Readonly<{
  id: string;
  adapter_name: string;
  is_deprecated?: boolean;
}>;
type Triad = Partial<Record<`default_${string}_adapter`, string | null>>;

async function getJson<T>(session: Session, url: string): Promise<T> {
  const res = await session.api.get(url);
  expect(res.ok(), `GET ${url}: ${res.status()}`).toBe(true);
  return (await res.json()) as T;
}

const interval = (page: Page) =>
  page.getByRole("textbox", { name: "Interval (minutes)" });

test.use({ v1Preview: ["UN17"] });

test.describe("P3-T06 Platform", { tag: DIST.both }, () => {
  test("is one page with five tabs; a tab is its own URL", async ({
    page,
    app,
  }) => {
    await app.goto(GENERAL);
    await expect(
      page.getByRole("heading", { level: 1, name: "Platform" }),
    ).toBeVisible();
    const tabs = page.getByRole("tablist", { name: "Platform sections" });
    await expect(tabs.getByRole("tab")).toHaveText([
      "General",
      "Access",
      "API keys",
      "Defaults",
      "Audit log",
    ]);
    await tabs.getByRole("tab", { name: "Defaults" }).click();
    await expect(page).toHaveURL(new RegExp(`/${DEFAULTS}$`));
    await expect(page.getByTestId("platform-defaults")).toBeVisible();
    await page.goBack();
    await expect(page.getByTestId("platform-general")).toBeVisible();
  });

  test.describe("General", () => {
    test("shows the organisation, fixed, with the user's role and the version", async ({
      page,
      app,
    }) => {
      await app.goto(GENERAL);
      for (const id of ["platform-org-name", "platform-org-id"]) {
        await expect(page.getByTestId(id)).not.toHaveValue("");
        await expect(page.getByTestId(id)).toHaveAttribute("readonly", "");
      }
      await expect(page.getByTestId("platform-your-role")).toHaveValue("Admin");
    });

    test("saves the notification interval, and it is there after a reload", async ({
      page,
      app,
      session,
      seed,
    }) => {
      const url = `${seed.prefix}/notifications/settings/`;
      const before = await getJson<{ club_interval_seconds: number }>(
        session,
        url,
      );
      const was = Math.round(before.club_interval_seconds / 60);
      const minutes = was === 15 ? 16 : 15;
      try {
        await app.goto(GENERAL);
        const status = page.getByTestId("platform-save-status");
        await expect(status).toHaveText("No changes");
        await interval(page).fill(String(minutes));
        await expect(status).toContainText(`Unsaved · was ${was}`);
        await page.getByRole("button", { name: "Save changes" }).click();
        await expect(
          page.getByText("Notification interval saved"),
        ).toBeVisible();
        await expect(status).toHaveText("No changes");

        await page.reload();
        await expect(interval(page)).toHaveValue(String(minutes));
      } finally {
        const restored = await session.api.patch(url, {
          data: before,
          headers: await session.csrfHeaders(),
        });
        expect(restored.ok(), "restoring the interval").toBe(true);
      }
    });

    test("refuses an interval outside 1 to 120 minutes", async ({
      page,
      app,
    }) => {
      await app.goto(GENERAL);
      await interval(page).fill("121");
      await interval(page).blur();
      await expect(
        page.getByText("Enter a whole number of minutes from 1 to 120."),
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "Save changes" }),
      ).toBeDisabled();
    });

    test("asks before a tab switch drops an unsaved change", async ({
      page,
      app,
    }) => {
      await app.goto(GENERAL);
      // Any value but the saved one.
      const edited = (await interval(page).inputValue()) === "42" ? "43" : "42";
      await interval(page).fill(edited);
      await page.getByRole("tab", { name: "Defaults" }).click();
      const ask = page.getByRole("alertdialog", {
        name: "Discard unsaved changes?",
      });
      // The confirm ignores an answer in its first 400 ms: answer until it closes.
      const answer = async (name: string) => {
        await expect(ask).toBeVisible();
        await expect(async () => {
          await ask.getByRole("button", { name }).click();
          await expect(ask).toBeHidden({ timeout: 500 });
        }).toPass();
      };
      await answer("Cancel");
      await expect(page).toHaveURL(new RegExp(`/${GENERAL}$`));
      await expect(interval(page)).toHaveValue(edited);

      await page.getByRole("tab", { name: "Defaults" }).click();
      await answer("Discard changes");
      await expect(page).toHaveURL(new RegExp(`/${DEFAULTS}$`));
    });

    test("is accessible in each theme", async ({ page, app }) => {
      await forEachTheme(page, async () => {
        await app.goto(GENERAL);
        await expect(interval(page)).toBeVisible();
        await expectAccessible(page);
      });
    });
  });

  test.describe("Defaults", () => {
    test("goes through loading, empty and error from the user's defaults", async ({
      page,
      app,
    }) => {
      await expectFiveStates(page, {
        open: () => app.goto(DEFAULTS),
        api: "**/api/v1/unstract/*/adapter/default_triad/",
        rest: (p) => p.getByTestId("platform-default-llm"),
        emptyBody: {},
        // The defaults are every user's own: no role is refused them.
        states: ["rest", "loading", "empty", "error"],
      });
    });

    test("changes the default LLM to another profile, and only that slot", async ({
      page,
      app,
      session,
      seed,
    }) => {
      const llms = (
        await getJson<Candidate[]>(
          session,
          `${seed.prefix}/adapter/?adapter_type=LLM`,
        )
      ).filter((a) => !a.is_deprecated);
      const triadUrl = `${seed.prefix}/adapter/default_triad/`;
      const before = await getJson<Triad>(session, triadUrl);
      const target = llms.find((a) => a.id !== before.default_llm_adapter);
      test.skip(
        !target || !before.default_llm_adapter,
        "needs a default LLM and a second LLM profile the user can use; the rig seeds no adapters (they need provider keys)",
      );
      if (!target) {
        return;
      }
      try {
        await app.goto(DEFAULTS);
        const row = page.getByTestId("platform-default-llm");
        await row.getByRole("button", { name: "Change" }).click();
        const picker = page.getByRole("dialog", {
          name: "Change the default LLM",
        });
        await picker
          .getByRole("radio", {
            name: target.adapter_name,
            exact: true,
          })
          .check();
        const posted = page.waitForRequest(
          (r) => r.method() === "POST" && r.url().endsWith("/default_triad/"),
        );
        await picker.getByRole("button", { name: "Set as default" }).click();
        expect((await posted).postDataJSON()).toEqual({
          llm_default: target.id,
        });
        await expect(
          page.getByText(`Default LLM set to ${target.adapter_name}`),
        ).toBeVisible();
        await expect(row).toContainText(target.adapter_name);
        const after = await getJson<Triad>(session, triadUrl);
        expect(after.default_embedding_adapter).toBe(
          before.default_embedding_adapter,
        );
      } finally {
        const restored = await session.api.post(triadUrl, {
          data: { llm_default: before.default_llm_adapter },
          headers: await session.csrfHeaders(),
        });
        expect(restored.ok(), "restoring the default LLM").toBe(true);
      }
    });

    test("says when none of the four is set, and each card offers Choose", async ({
      page,
      app,
    }) => {
      await page.route("**/api/v1/unstract/*/adapter/default_triad/", (r) =>
        r.request().method() === "GET" ? r.fulfill({ json: {} }) : r.continue(),
      );
      await app.goto(DEFAULTS);
      await expect(
        page.getByText("None of the four defaults is set"),
      ).toBeVisible();
      for (const slot of ["llm", "embedding", "vector_db", "x2text"]) {
        await expect(
          page
            .getByTestId(`platform-default-${slot}`)
            .getByRole("button", { name: "Choose" }),
        ).toBeVisible();
      }
    });

    test("calls out a default the user can no longer use", async ({
      page,
      app,
    }) => {
      await page.route("**/api/v1/unstract/*/adapter/default_triad/", (r) =>
        r.request().method() === "GET"
          ? r.fulfill({
              json: {
                default_llm_adapter: "00000000-0000-0000-0000-000000000000",
              },
            })
          : r.continue(),
      );
      await app.goto(DEFAULTS);
      await expect(
        page.getByText("The default LLM no longer exists"),
      ).toBeVisible();
      await expect(page.getByTestId("platform-default-llm")).toHaveAttribute(
        "data-state",
        "missing",
      );
    });

    test.fixme(
      "names who deleted a default, when, and the runs it failed",
      () => {
        // Deleting an adapter nulls the default (FK SET_NULL) and nothing records
        // who, when or which runs failed for it: no backend yet (spec N6/N7).
      },
    );

    test("is accessible in each theme, with the picker open", async ({
      page,
      app,
    }) => {
      await forEachTheme(page, async () => {
        await app.goto(DEFAULTS);
        const row = page.getByTestId("platform-default-llm");
        await expect(row).toBeVisible();
        await expectAccessible(page);
        await row.getByRole("button").click();
        await expect(page.getByRole("dialog")).toBeVisible();
        await expectAccessible(page);
        await page.keyboard.press("Escape");
      });
    });
  });
});
