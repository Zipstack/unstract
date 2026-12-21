import { expectNoA11yViolations, galleryMarkup, renderV1 } from "@v1/test";
import { describe, expect, it } from "vitest";
import { SCREEN_STATES_GALLERY } from "./screen-states.gallery";

// React ids follow the render count, so they are normalised.
const stableIds = (doc: string) => doc.replace(/_r_[0-9a-z]+_/g, "_id_");

/*
 * One file for every variant, so a markup or class change shows in review.
 * Markdown rather than a `.snap`, because v1 holds no `.snap` files.
 */
it("matches the committed markup of every variant", async () => {
  await expect(
    stableIds(galleryMarkup("Screen states markup", SCREEN_STATES_GALLERY)),
  ).toMatchFileSnapshot("./__snapshots__/markup.md");
});

describe.each([
  "light",
  "dark",
  "unstract",
] as const)("gallery in %s", (theme) => {
  it.each(
    SCREEN_STATES_GALLERY.map((entry) => [entry.name, entry.element]),
  )("passes the accessibility scan: %s", async (_name, element) => {
    const { container } = renderV1(element, { theme });
    expect(document.querySelector(`[data-theme="${theme}"]`)).not.toBeNull();
    await expectNoA11yViolations(container);
  });
});
