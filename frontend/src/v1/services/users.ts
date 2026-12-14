import { http, orgPath, type RequestOptions } from "./http";

/*
 * Changing the organisation's members: invite, change a role, remove. The
 * list itself is `memberQueries` in `members.ts`. The auth plugin decides
 * what works: OSS has no invitations or removal, SSO organisations refuse
 * some of it with a 403 that says why.
 */

/** The backend takes at most this many addresses per invite or removal (`MAX_EMAIL_IN_REQUEST`). */
export const MAX_EMAILS_PER_REQUEST = 10;

/** What became of one invited address. */
export type InviteResult = Readonly<{
  email: string;
  ok: boolean;
  /** The backend's words, e.g. "User is already part of current organization". */
  message: string;
}>;

type RawInviteResult = Readonly<{
  email: string;
  status: string;
  message?: string;
}>;

/**
 * `POST users/invite/`, one request for every address. `role` is the role's
 * name, as `GET roles` gives it; the identity provider may coerce an unknown
 * one to the member role.
 */
export async function inviteMembers(
  emails: readonly string[],
  role: string,
  { signal, org }: RequestOptions = {},
): Promise<readonly InviteResult[]> {
  const { data } = await http.post<{ message?: unknown }>(
    orgPath("/users/invite/", org),
    { users: emails.map((email) => ({ email, role })) },
    { signal },
  );
  if (!Array.isArray(data?.message)) {
    throw new TypeError("Invite reply carried no results");
  }
  return (data.message as readonly RawInviteResult[]).map((r) => ({
    email: r.email,
    ok: r.status === "success",
    message: r.message ?? "",
  }));
}

/**
 * `POST users/role/`. `role` is the role's `id` where the identity provider
 * has ids (Auth0), else its name (OSS). The backend refuses to demote the
 * only admin with a 403.
 */
export async function setMemberRole(
  email: string,
  role: string,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.post(orgPath("/users/role/", org), { email, role }, { signal });
}

/** `DELETE users/` for one member. */
export async function removeMember(
  email: string,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.delete(orgPath("/users/", org), {
    data: { emails: [email] },
    signal,
  });
}
