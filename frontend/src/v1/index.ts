/*
 * Public entry of the v1 frontend — the only v1 module v0 may import, as
 * `@v1`. Lint rejects any other v0 → v1 import (see src/v1/README.md).
 *
 * Empty until the version switch (UN-4271) mounts v1 through it.
 */
<<<<<<< HEAD
export {};
=======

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
  signOutWhenSignedOutElsewhere,
} from "@v1/lib/browserStorage";
>>>>>>> cf33fd75c ([FIX] Clear browser storage on logout (#2491))
