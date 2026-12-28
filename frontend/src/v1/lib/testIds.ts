/**
 * Test ids of the shared screen states, which the E2E five-state helper
 * (`tests/e2e/ui-v1`) re-exports so the two cannot drift. The screen-state kit
 * (`components/patterns/screen-states`) emits every one; `QueryView` emits
 * loading, error and no-permission through it, and `DataTable` emits loading and error on its own.
 */
export const STATE_TEST_IDS = {
  loading: "v1-state-loading",
  empty: "v1-state-empty",
  noResults: "v1-state-no-results",
  error: "v1-state-error",
  noPermission: "v1-state-no-permission",
} as const;
