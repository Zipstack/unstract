/**
 * P2-T01 app shell (UN-4274): the top bar, the rail, the context bar and the
 * tab bar around P0-T03's demo pages (`/:orgName/v1-demo`, two bars, and
 * `/:orgName/v1-demo-review/details`, three bars), which the E2E image
 * registers (VITE_V1_DEV_ROUTES=true).
 *
 * No destination has a v1 page yet, so every rail link leads to v0. The
 * shell's unit tests run without layout; the sizes and the scrolling are
 * proven here, at the 1440 by 900 of the frames (below 1280 the rail starts
 * collapsed).
 */

import type { Locator, Page } from "@playwright/test";
import {
  APP_MOUNTED_SELECTOR,
  RAIL_STORAGE_KEY,
  SHELL_SLOT_SELECTORS,
  V1_ROOT_SELECTOR,
} from "../contract/v1-ui.ts";
import {
  currentDistribution,
  DIST,
  expect,
  type Session,
  test,
} from "../fixtures/index.ts";
import { settle } from "../fixtures/settle.ts";
import { expectAccessible, forEachTheme } from "../helpers/index.ts";
import { routeRegex } from "../helpers/routes.ts";

type Destination = Readonly<{
  label: string;
  /** The v0 route under `/<orgName>`. */
  path: string;
  /** Shown only when a plugin provides it (cloud). */
  plugin?: boolean;
  /** Its accessible name, when not the label. */
  name?: string;
}>;

/** The rail, in order (shell/destinations.ts). Platform opens a flyout. */
const DESTINATIONS: readonly Destination[] = [
  { label: "Prompt Studio", path: "tools" },
  {
    label: "Agentic Studio",
    path: "agentic-prompt-studio",
    plugin: true,
    name: "Agentic Studio BETA",
  },
  { label: "Workflows", path: "workflows" },
  { label: "API Deployments", path: "api" },
  { label: "ETL Pipelines", path: "etl" },
  { label: "Task Pipelines", path: "task" },
  { label: "Dashboard", path: "dashboard" },
  { label: "Logs", path: "logs" },
  { label: "Human Review", path: "review", plugin: true },
  { label: "LLMs", path: "settings/llms" },
  { label: "Vector DBs", path: "settings/vectorDbs" },
  { label: "Embedding", path: "settings/embedding" },
  { label: "Text Extractor", path: "settings/textExtractor" },
  { label: "Connectors", path: "settings/connectors" },
  { label: "Platform", path: "settings/platform" },
];

const PLATFORM = "Platform";
const nameOf = (d: Destination) => d.name ?? d.label;
const CORE = DESTINATIONS.filter((d) => !d.plugin);

const rail = (page: Page) => page.getByRole("navigation", { name: "Main" });

/** The rail's destinations: its links and the Platform menu button. */
const items = (page: Page): Locator =>
  rail(page).locator("a, button[aria-haspopup='menu']");

/** The rail shows exactly these destinations, in this order, by accessible name. */
async function expectItems(
  page: Page,
  expected: readonly Destination[],
): Promise<void> {
  await expect(items(page)).toHaveCount(expected.length);
  for (const [index, d] of expected.entries()) {
    await expect(items(page).nth(index)).toHaveAccessibleName(nameOf(d));
  }
}

/** The destinations this rail shows: every core one, plus the plugin ones present. */
async function shownDestinations(page: Page): Promise<Destination[]> {
  const shown: Destination[] = [];
  for (const d of DESTINATIONS) {
    if (
      !d.plugin ||
      (await rail(page)
        .getByRole("link", { name: nameOf(d) })
        .count())
    ) {
      shown.push(d);
    }
  }
  await expectItems(page, shown);
  return shown;
}

async function openDemo(
  app: { goto(route: string): Promise<unknown> },
  page: Page,
  route = "v1-demo",
): Promise<void> {
  await app.goto(route);
  await expect(page.locator(V1_ROOT_SELECTOR)).toBeVisible();
  await expect(rail(page)).toBeVisible();
}

async function expectV0At(page: Page, session: Session, path: string) {
  await expect(page).toHaveURL(
    routeRegex(`/${encodeURIComponent(session.orgName)}/${path}`),
  );
  // Before the SPA mounts there is no v1 root either; wait until it has.
  await expect(page.locator(APP_MOUNTED_SELECTOR).first()).toBeVisible();
  await settle(page);
  await expect(page.locator(V1_ROOT_SELECTOR)).toHaveCount(0);
}

const toggle = (page: Page, action: "Collapse" | "Expand") =>
  page.getByRole("button", { name: `${action} sidebar` });

test.use({ viewport: { width: 1440, height: 900 } });

test.describe("P2-T01 app shell: OSS rail", { tag: DIST.oss }, () => {
  test("lists the thirteen OSS destinations, in order", async ({
    page,
    app,
  }) => {
    await openDemo(app, page);
    await expectItems(page, CORE);
  });
});

test.describe("P2-T01 app shell: cloud rail", { tag: DIST.cloud }, () => {
  test("lists all fifteen destinations, the plugins' two included", async ({
    page,
    app,
  }) => {
    await openDemo(app, page);
    await expectItems(page, DESTINATIONS);
    const badge = rail(page).getByRole("link", { name: "Agentic Studio BETA" });
    await expect(badge).toBeVisible();
    await expect(
      rail(page).getByRole("link", { name: "Human Review" }),
    ).toBeVisible();

    await toggle(page, "Collapse").click();
    await expect(toggle(page, "Expand")).toBeVisible();
    await expectItems(page, DESTINATIONS);
  });
});

test.describe("P2-T01 app shell", { tag: DIST.all }, () => {
  // On every distribution (on-prem has no count test of its own): all
  // thirteen core destinations, in order, with any plugin ones in their places.
  test(`the rail lists the ${currentDistribution()} destinations around a demo page`, async ({
    page,
    app,
  }) => {
    await openDemo(app, page);
    await shownDestinations(page);
  });

  test("every destination lands on its v0 page, and the demo page is v1 again after", async ({
    page,
    app,
    session,
  }) => {
    // One v0 page load and one v1 page load per destination.
    test.setTimeout(180_000);
    await openDemo(app, page);
    const links = (await shownDestinations(page)).filter(
      (d) => d.label !== PLATFORM,
    );
    for (const d of links) {
      // Each step starts and ends on the demo page.
      const body = async () => {
        await rail(page)
          .getByRole("link", { name: nameOf(d) })
          .click();
        await expectV0At(page, session, d.path);
        await openDemo(app, page);
        await expect(page.getByTestId("v1-demo")).toBeVisible();
      };
      await test.step(d.label, body); // NOSONAR: steps share one page, so they run in order
    }
  });

  test("the rail is walked by keyboard, and Ctrl/Cmd+B collapses it with the names kept", async ({
    page,
    app,
    session,
  }) => {
    await openDemo(app, page);
    const shown = await shownDestinations(page);

    await toggle(page, "Collapse").focus();
    for (const d of shown) {
      await page.keyboard.press("Tab");
      await expect(page.locator(":focus")).toHaveAccessibleName(nameOf(d));
    }

    // Shift+Tab back to Workflows, then follow it with Enter.
    const workflows = shown.findIndex((d) => d.label === "Workflows");
    for (let i = shown.length - 1; i > workflows; i--) {
      await page.keyboard.press("Shift+Tab");
    }
    await expect(page.locator(":focus")).toHaveAccessibleName("Workflows");
    await page.keyboard.press("Enter");
    await expectV0At(page, session, "workflows");

    await openDemo(app, page);
    await expect(toggle(page, "Collapse")).toBeVisible();
    await page.keyboard.press("ControlOrMeta+b");
    await expect(toggle(page, "Expand")).toBeVisible();
    await expectItems(page, shown);
    await page.keyboard.press("ControlOrMeta+b");
    await expect(toggle(page, "Collapse")).toBeVisible();
  });

  test("a collapsed rail stays collapsed after a reload", async ({
    page,
    app,
  }) => {
    await openDemo(app, page);
    await toggle(page, "Collapse").click();
    await expect(toggle(page, "Expand")).toBeVisible();
    expect(
      await page.evaluate((key) => localStorage.getItem(key), RAIL_STORAGE_KEY),
    ).toBe("collapsed");

    await page.reload();
    await expect(toggle(page, "Expand")).toBeVisible();
    const box = await page.locator(SHELL_SLOT_SELECTORS.rail).boundingBox();
    expect(box?.width).toBe(60);
  });

  test("the Platform flyout opens on click and its first row lands on Platform settings", async ({
    page,
    app,
    session,
  }) => {
    await openDemo(app, page);
    const platform = rail(page).getByRole("button", { name: PLATFORM });
    await expect(platform).toHaveAttribute("aria-haspopup", "menu");
    await platform.click();
    const menu = page.getByRole("menu", { name: PLATFORM });
    await expect(menu).toBeVisible();
    // The seeded user is an organisation admin: all four rows.
    const rows = menu.getByRole("menuitem");
    await expect(rows).toHaveText([
      "General",
      "Access",
      "API keys",
      "Defaults",
    ]);
    await rows.first().click();
    await expectV0At(page, session, "settings/platform");
  });

  for (const state of ["expanded", "collapsed"] as const) {
    test(`the regions have the frames' sizes and only main scrolls (rail ${state})`, async ({
      page,
      app,
    }) => {
      await openDemo(app, page, "v1-demo-review/details");
      if (state === "collapsed") {
        await toggle(page, "Collapse").click();
        await expect(toggle(page, "Expand")).toBeVisible();
      }
      const box = async (region: Locator) => {
        const b = await region.boundingBox();
        expect(b, String(region)).not.toBeNull();
        return b as NonNullable<typeof b>;
      };
      const railWidth = state === "expanded" ? 240 : 60;
      expect(await box(page.getByRole("banner"))).toMatchObject({
        y: 0,
        height: 56,
        width: 1440,
      });
      expect(await box(page.locator(SHELL_SLOT_SELECTORS.rail))).toMatchObject({
        x: 0,
        y: 56,
        width: railWidth,
        height: 900 - 56,
      });
      expect(
        await box(page.locator(SHELL_SLOT_SELECTORS.contextBar)),
      ).toMatchObject({
        x: railWidth,
        y: 56,
        height: 52,
      });
      expect(
        await box(page.locator(`${SHELL_SLOT_SELECTORS.tabBar} > *`)),
      ).toMatchObject({
        y: 56 + 52,
        height: 44,
      });
      // The first item sits 12 into the rail's body, below a 28px group
      // header when expanded; the next follows 6 after (frames 1179:201, :241).
      const [first, second] = await rail(page)
        .getByRole("link")
        .evaluateAll((links) =>
          links.slice(0, 2).map((a) => a.getBoundingClientRect().toJSON()),
        );
      expect(first).toMatchObject({
        y: 56 + 52 + 12 + (state === "expanded" ? 28 + 6 : 0),
        height: 36,
      });
      expect(second.y - (first.y + first.height)).toBe(6);
      const main = page.getByRole("main");
      expect(await main.boundingBox()).toMatchObject({
        x: railWidth,
        y: 56 + 52 + 44,
        width: 1440 - railWidth,
        height: 900 - 56 - 52 - 44,
      });
      expect(
        await main.evaluate((el) => {
          const s = getComputedStyle(el);
          return [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft];
        }),
      ).toEqual(["24px", "32px", "24px", "32px"]);

      // Tall content: main scrolls, the document does not, nothing scrolls sideways.
      const scroll = await main.evaluate((el) => {
        // Inside the page's own element, as a page's content would be: a
        // direct child of main would be a flex item and shrink to fit.
        const tall = document.createElement("div");
        tall.style.height = "3000px";
        el.firstElementChild?.append(tall);
        el.scrollTop = 400;
        window.scrollTo(0, 400);
        const doc = document.scrollingElement as Element;
        return {
          mainScrollTop: el.scrollTop,
          windowScrollY: window.scrollY,
          docOverflowY: doc.scrollHeight - doc.clientHeight,
          docOverflowX: doc.scrollWidth - doc.clientWidth,
          mainOverflowX: el.scrollWidth - el.clientWidth,
        };
      });
      expect(scroll).toEqual({
        mainScrollTop: 400,
        windowScrollY: 0,
        docOverflowY: 0,
        docOverflowX: 0,
        mainOverflowX: 0,
      });
      expect((await box(page.getByRole("banner"))).y).toBe(0);
    });
  }

  test("accessible in every theme: two bars (demo page)", async ({
    page,
    app,
  }) => {
    await forEachTheme(page, async (theme) => {
      await openDemo(app, page);
      await expect(page.getByTestId("v1-demo")).toBeVisible();
      await expectAccessible(page, { label: `two-bar-${theme}` });
    });
  });

  test("accessible in every theme: three bars (demo review page)", async ({
    page,
    app,
  }) => {
    await forEachTheme(page, async (theme) => {
      await openDemo(app, page, "v1-demo-review/details");
      await expect(
        page.getByRole("tablist", { name: "Review views" }),
      ).toBeVisible();
      await expectAccessible(page, { label: `three-bar-${theme}` });
    });
  });
});
