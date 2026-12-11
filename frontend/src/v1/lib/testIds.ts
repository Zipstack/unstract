/**
 * Test ids of the shared screen states, which the E2E five-state helper
 * (`tests/e2e/ui-v1`) re-exports so the two cannot drift. `QueryView` emits
 * loading and error, `NoPermission` no-permission. `empty` has no shared
 * component yet; a screen's empty state carries it until one exists.
 */
export const STATE_TEST_IDS = {
  loading: "v1-state-loading",
  empty: "v1-state-empty",
  error: "v1-state-error",
  noPermission: "v1-state-no-permission",
} as const;
