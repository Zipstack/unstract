/**
 * The document viewer's gallery, as its browser tests need it: the route,
 * the section test ids, the long PDF's page count, the target marks and the
 * generated workbook's shape.
 * Read from the frontend's own module, which imports nothing, so the spec and
 * the gallery cannot drift.
 */

export {
  GALLERY_IDS,
  LONG_PDF_PAGES,
  MARK_RGB,
  SPREADSHEET_ROWS,
  SPREADSHEET_SHEETS,
  TARGETS,
  VIEWER_GALLERY_ROUTE,
  VIEWER_GALLERY_TEST_ID_PREFIX,
  type ViewerTarget,
} from "../../../../frontend/src/v1/components/patterns/document-viewer/gallery.targets.ts";
