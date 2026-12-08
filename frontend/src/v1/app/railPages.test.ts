import { DOCUMENT_STUDIO } from "@v1/shell";
import {
  type Destination,
  isActive,
  type MenuRow,
} from "@v1/shell/destinations";
import { expect, it } from "vitest";
import { DEMO_PAGES, PAGES } from "./registry/entries";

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
function linkedPages() {
  const linked: {
    name: string;
    item: MenuRow | Destination;
    railItem: Destination;
  }[] = [];
  for (const group of DOCUMENT_STUDIO.groups) {
    for (const item of group.items) {
      if (item.page) {
        linked.push({ name: item.id, item, railItem: item });
      }
      for (const row of item.menu ?? []) {
        if (row.page) {
          linked.push({
            name: `${item.id}/${row.id}`,
            item: row,
            railItem: item,
          });
        }
      }
    }
  }
  return linked;
}

it("links every rail destination's page to a declared page, on one of its routes, active there", () => {
  const declared = [...PAGES, ...DEMO_PAGES];
  for (const { name, item, railItem } of linkedPages()) {
    const page = item.page;
    if (!page) {
      continue;
    }
    const entry = declared.find((e) => e.page === page.key);
    expect(entry, `${name}: page ${page.key} is not in PAGES`).toBeDefined();
    expect(
      entry?.v1Routes,
      `${name}: ${page.pattern} is not a route of ${page.key}`,
    ).toContain(page.pattern);
    const path = example(page.pattern);
    expect(isActive(item, ORG, path), `${name} is not active on ${path}`).toBe(
      true,
    );
    expect(
      isActive(railItem, ORG, path),
      `${railItem.id} is not active on ${path}`,
    ).toBe(true);
  }
});
