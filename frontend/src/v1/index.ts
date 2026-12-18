/*
 * Public entry of the v1 frontend — the only v1 module v0 may import, as
 * `@v1`. Lint rejects any other v0 → v1 import (see src/v1/README.md).
 *
 * Keep this light: v0 loads it eagerly, so it holds the version switch and
 * the registry, and the v1 tree itself loads only when a v1 page renders.
 */

export {
  resolveUrl,
  setOldVersion,
  v1DevRoutesEnabled,
} from "@v1/app/api";
export type {
  Distribution,
  PageKey,
  RegistryEntry,
} from "@v1/app/registry/types";
export { VersionSwitch, type VersionSwitchProps } from "@v1/app/VersionSwitch";
export {
  clearBrowserStorage,
  clearUserLocalStorage,
} from "@v1/lib/browserStorage";
// The spreadsheet parser, shared with v0's Prompt Studio preview so both
// versions read files the same way and enforce the same limits. Light: the
// worker and SheetJS load only when a spreadsheet is opened.
export {
  openSpreadsheet,
  type SpreadsheetHandle,
} from "@v1/lib/spreadsheet/client";
export { spreadsheetFormatOf } from "@v1/lib/spreadsheet/format";
export {
  MAX_FILE_BYTES,
  MAX_LOAD_ALL_ROWS,
  MAX_UNPACKED_BYTES,
} from "@v1/lib/spreadsheet/limits";
export {
  type BlockRequest,
  type CellRange,
  type SheetMeta,
  SpreadsheetError,
  type SpreadsheetFailure,
  type SpreadsheetFormat,
  type SpreadsheetSource,
} from "@v1/lib/spreadsheet/types";
export {
  followRefusalLogout,
  signOutWhenSignedOutElsewhere,
} from "@v1/services/logout";
