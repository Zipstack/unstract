/*
 * The public API of the adapter and connector profile flows (P2-T05). P2-T09,
 * P3-T01…T05, P5-T06 and P5-T17 build on it: add to it, do not rename it.
 */
export {
  DEFAULT_CONNECTOR_MODES,
  type ProfileApi,
  profileApi,
  type SaveInput,
  type TestOutcome,
} from "./api";
export { GroupedProfiles, type GroupedProfilesProps } from "./GroupedProfiles";
export { ProfileDrawer, type ProfileDrawerProps } from "./ProfileDrawer";
export {
  ProfileFlowDialog,
  type ProfileFlowDialogProps,
} from "./ProfileFlowDialog";
export { ProfileListSeam, type ProfileListSeamProps } from "./ProfileListSeam";
export { isNoOpProvider, normaliseProviderName } from "./providers";
export { TestStatus } from "./TestStatus";
export type {
  Profile,
  ProfileTarget,
  Provider,
  ProviderForm,
} from "./types";
export {
  type DeleteProfileOptions,
  useDeleteProfile,
} from "./useDeleteProfile";
export {
  type ProfilePermissions,
  useProfilePermissions,
} from "./usePermissions";
