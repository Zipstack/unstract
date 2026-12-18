import { expectNoA11yViolations, galleryMarkup, renderV1 } from "@v1/test";
import { describe, expect, it } from "vitest";
import { FILE_INPUT_GALLERY } from "./file-input.gallery";

// React's useId values come from a counter shared by every render in the
// file, so they are replaced with a stable placeholder.
const stableIds = (html: string) => html.replace(/_r_[0-9a-z]+_/g, "_id_");

// Markdown rather than a `.snap`, because v1 holds no `.snap` files.
it("matches the committed markup of every gallery entry", async () => {
  await expect(
    stableIds(galleryMarkup("File inputs markup", FILE_INPUT_GALLERY)),
  ).toMatchFileSnapshot("./__snapshots__/markup.md");
});

describe.each([
  "light",
  "dark",
  "unstract",
] as const)("gallery in %s", (theme) => {
  it.each(
    FILE_INPUT_GALLERY.map((entry) => [entry.name, entry.element]),
  )("passes the accessibility scan: %s", async (_name, element) => {
    const { container } = renderV1(element, { theme });
    expect(document.querySelector(`[data-theme="${theme}"]`)).not.toBeNull();
    await expectNoA11yViolations(container);
  });
});
