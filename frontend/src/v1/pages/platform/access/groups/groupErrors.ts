import { toApiError } from "@v1/services/errors";

/*
 * The group endpoints raise their limits as `{code, detail}` validation
 * errors, which arrive as the fields `code` and `detail`.
 */
const CODES: Readonly<Record<string, string>> = {
  MAX_GROUPS_PER_ORG_EXCEEDED:
    "The organisation has as many groups as it may. Delete one first.",
  MAX_MEMBERS_PER_GROUP_EXCEEDED:
    "That would put more people in the group than it may hold.",
  USERS_NOT_IN_ORG:
    "Someone picked has left the organisation. Reload and pick again.",
};

/** Words for a failed group call: the limit it hit, else the server's message. */
export function groupErrorMessage(error: unknown): string {
  const api = toApiError(error);
  const code = api.fieldErrors.code?.[0];
  if (code && CODES[code]) {
    return CODES[code];
  }
  return api.fieldErrors.detail?.[0] ?? api.message;
}
