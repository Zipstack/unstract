import { expectGalleryAccessible, galleryMarkup } from "@v1/test";
import { expect, it } from "vitest";
import { LAYOUT_GALLERY } from "./layout.gallery";

// Card names its section with a useId id, whose counter runs across the file,
// so ids are replaced with a stable placeholder.
const stableIds = (markup: string) => markup.replace(/_r_[0-9a-z]+_/g, "_id_");

// Markdown rather than a `.snap`, because v1 holds no `.snap` files.
it("matches the committed markup of every gallery entry", async () => {
  await expect(
    stableIds(galleryMarkup("Layout display markup", LAYOUT_GALLERY)),
  ).toMatchFileSnapshot("./__snapshots__/layout.markup.md");
});

it("every gallery entry passes axe", () =>
  expectGalleryAccessible(LAYOUT_GALLERY));
