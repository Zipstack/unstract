import { DOCUMENT_STUDIO, LLM_WHISPERER } from "@v1/shell";
import {
  type Destination,
  type DestinationPage,
  isActive,
  type MenuRow,
  type ShellProduct,
} from "@v1/shell/destinations";
import { Bot } from "lucide-react";
import { describe, expect, it } from "vitest";
import { DEMO_PAGES, PAGES } from "./registry/entries";
import type { RegistryEntry } from "./registry/types";

const ORG = "acme";

/** A v1 pattern as a concrete path: the organisation filled, other params made up. */
function example(pattern: string): string {
  return pattern
    .split("/")
    .map((segment) => {
      if (segment === ":orgName") {
        return ORG;
      }
      return segment.startsWith(":") ? "x" : segment;
    })
    .join("/");
}

/** Every item and flyout row that names a v1 page, with the rail item that shows it as active. */
function linkedPages(products: readonly ShellProduct[]) {
  const linked: {
    name: string;
    item: MenuRow | Destination;
    page: DestinationPage;
    railItem: Destination;
  }[] = [];
  for (const group of products.flatMap((p) => p.groups)) {
    for (const item of group.items) {
      if (item.page) {
        linked.push({ name: item.id, item, page: item.page, railItem: item });
      }
      for (const row of item.menu ?? []) {
        if (row.page) {
          linked.push({
            name: `${item.id}/${row.id}`,
            item: row,
            page: row.page,
            railItem: item,
          });
        }
      }
    }
  }
  return linked;
}

/**
 * What is wrong with the products' page links: each page must be declared,
 * its pattern one of the page's routes, and the item and its rail item active
 * on that route.
 */
function railPageProblems(
  products: readonly ShellProduct[],
  declared: readonly RegistryEntry[],
): string[] {
  const problems: string[] = [];
  for (const { name, item, page, railItem } of linkedPages(products)) {
    const entry = declared.find((e) => e.page === page.key);
    if (!entry) {
      problems.push(`${name}: page ${page.key} is not in PAGES`);
      continue;
    }
    if (!entry.v1Routes.includes(page.pattern)) {
      problems.push(`${name}: ${page.pattern} is not a route of ${page.key}`);
      continue;
    }
    const path = example(page.pattern);
    if (!isActive(item, ORG, path)) {
      problems.push(`${name} is not active on ${path}`);
    }
    if (railItem !== item && !isActive(railItem, ORG, path)) {
      problems.push(`${railItem.id} is not active on ${path}`);
    }
  }
  return problems;
}

// No rail destination declares a page yet, so this finds nothing to check
// until the first page lands; the tests below prove the checker itself.
it("links every rail destination's page to a declared page, on one of its routes, active there", () => {
  expect(railPageProblems([DOCUMENT_STUDIO, LLM_WHISPERER], PAGES)).toEqual([]);
});

describe("railPageProblems", () => {
  const product = (items: Destination[]): ShellProduct => ({
    ...DOCUMENT_STUDIO,
    groups: [{ id: "g", label: "G", items }],
  });
  const item = (over: Partial<Destination>): Destination => ({
    id: "demo",
    label: "Demo",
    icon: Bot,
    v0Path: "/:orgName/v0-demo",
    ...over,
  });

  it("passes a page that is declared, one of its routes, and active there", () => {
    const good = item({
      page: { key: "DEMO-PAGE", pattern: "/:orgName/v1-demo" },
      activeOn: ["/:orgName/v1-demo"],
    });
    expect(railPageProblems([product([good])], DEMO_PAGES)).toEqual([]);
  });

  it("reports a page that is not declared, not on its routes, or not active", () => {
    const products = [
      product([
        item({
          id: "undeclared",
          page: { key: "UN99", pattern: "/:orgName/v1-demo" },
          activeOn: ["/:orgName/v1-demo"],
        }),
        item({
          id: "off-route",
          page: { key: "DEMO-PAGE", pattern: "/:orgName/elsewhere" },
          activeOn: ["/:orgName/elsewhere"],
        }),
        item({
          id: "inactive",
          page: { key: "DEMO-PAGE", pattern: "/:orgName/v1-demo" },
        }),
      ]),
    ];
    expect(railPageProblems(products, DEMO_PAGES)).toEqual([
      "undeclared: page UN99 is not in PAGES",
      "off-route: /:orgName/elsewhere is not a route of DEMO-PAGE",
      "inactive is not active on /acme/v1-demo",
    ]);
  });

  it("checks a flyout row's page and that its rail item is active there", () => {
    const row = {
      id: "row",
      label: "Row",
      description: "A row",
      icon: Bot,
      v0Path: "/:orgName/v0-row",
      page: { key: "DEMO-PAGE", pattern: "/:orgName/v1-demo" },
    } as const;
    const withRow = item({ id: "menu", menu: [row] });
    expect(railPageProblems([product([withRow])], DEMO_PAGES)).toEqual([
      "menu/row is not active on /acme/v1-demo",
      "menu is not active on /acme/v1-demo",
    ]);
  });
});
