/*
 * Public entry of the v1 frontend — the only v1 module v0 may import, as
 * `@v1`. Lint rejects any other v0 → v1 import (see src/v1/README.md).
 */
export {
  clearBrowserStorage,
  clearUserLocalStorage,
  signOutWhenSignedOutElsewhere,
} from "@v1/lib/browserStorage";
