/*
 * The share access pattern (P2-T06): one share dialog for every shareable
 * resource, and the people and group picker it is built on.
 */
export {
  type AccessRole,
  type AccessRow,
  type ApplyStep,
  accessRows,
  canDropOwner,
  draftFrom,
  groupValue,
  type PrincipalValue,
  parsePrincipal,
  planChanges,
  ROLE_LABELS,
  type ShareDraft,
  userValue,
} from "./draft";
export { PrincipalPicker, type PrincipalPickerProps } from "./PrincipalPicker";
export {
  ShareAccessDialog,
  type ShareAccessDialogProps,
} from "./ShareAccessDialog";
export { ShareAccessForm, type ShareAccessFormProps } from "./ShareAccessForm";
export {
  runApplySteps,
  type ShareAccessQueries,
  ShareApplyError,
  useApplyShare,
  useShareAccess,
} from "./useShareAccess";
