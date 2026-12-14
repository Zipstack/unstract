/* Fixtures for Platform → Access, typed against the services it reads. */

import type { Capability } from "@v1/lib/permissions";
import type { Member } from "@v1/services/members";
import { apiPath, HttpResponse, http, type TestSession } from "@v1/test";

const DAY = 24 * 60 * 60 * 1000;
const ago = (ms: number): string => new Date(Date.now() - ms).toISOString();
const ahead = (ms: number): string => new Date(Date.now() + ms).toISOString();

/** `GET users/`: two admins (Ada is DEFAULT_SESSION), two members and a service account. */
export const accessMembers: Member[] = [
  {
    id: "1",
    email: "ada@example.com",
    role: "admin",
    is_admin: true,
    is_service_account: false,
  },
  {
    id: "2",
    email: "grace@example.com",
    role: "admin",
    is_admin: true,
    is_service_account: false,
  },
  {
    id: "3",
    email: "kevin@example.com",
    role: "user",
    is_admin: false,
    is_service_account: false,
  },
  {
    id: "4",
    email: "arun@example.com",
    role: "user",
    is_admin: false,
    is_service_account: false,
  },
  {
    id: "9",
    email: "key-bot@example.com",
    role: "user",
    is_admin: false,
    is_service_account: true,
  },
];

/** `GET invitation/` as sent: one expired, one fresh. */
export const accessInvitations = () => [
  {
    id: "inv-old",
    email: "harini@example.com",
    created_at: ago(21 * DAY),
    expires_at: ago(14 * DAY),
  },
  {
    id: "inv-new",
    email: "wilson@example.com",
    created_at: ago(2 * DAY),
    expires_at: ahead(5 * DAY),
  },
];

/** `GET roles` as OSS sends it (no ids). */
export const ossRoles = [
  { id: null, name: "admin", description: null },
  { id: null, name: "user", description: null },
];

/** `GET roles` as the cloud identity provider sends it: ids, and a staff role. */
export const cloudRoles = [
  { id: "rol_A", name: "unstract_admin", description: "Admin" },
  { id: "rol_U", name: "unstract_user", description: "User" },
  { id: "rol_R", name: "unstract_reviewer", description: "Reviews" },
  { id: "rol_P", name: "unstract_platform_admin", description: "Staff" },
];

/** `GET users/` on cloud, where roles carry the `unstract_` prefix. */
export const cloudMembers: Member[] = accessMembers.map((m) => ({
  ...m,
  role: `unstract_${m.role}`,
}));

/** `GET groups/` as sent. */
export const accessGroups = () => [
  {
    id: 11,
    name: "QA",
    description: "Testing team",
    created_by: 2,
    member_count: 1,
    created_at: "2026-04-04T10:00:00Z",
    modified_at: "2026-04-04T10:00:00Z",
  },
  {
    id: 12,
    name: "Demo (GTM)",
    description: "",
    created_by: 77,
    member_count: 0,
    created_at: "2026-03-12T10:00:00Z",
    modified_at: "2026-03-12T10:00:00Z",
  },
];

/** `GET groups/{id}/members/` as sent, by group id. */
export const accessGroupMembers: Readonly<
  Record<number, readonly Record<string, unknown>[]>
> = {
  11: [
    {
      user_id: 4,
      email: "arun@example.com",
      display_name: "arun@example.com",
      is_service_account: false,
      joined_at: "2026-04-04T10:00:00Z",
    },
  ],
  12: [],
};

/** `GET groups/{id}/resources/` as sent, by group id. */
export const accessGroupResources: Readonly<
  Record<number, readonly Record<string, unknown>[]>
> = {
  11: [
    { resource_type: "workflow", resource_id: "w1", name: "Invoice split" },
    { resource_type: "workflow", resource_id: "w2", name: "Claims intake" },
    {
      resource_type: "api_deployment",
      resource_id: "a1",
      name: "invoice-api",
    },
  ],
  12: [],
};

export const allCapabilities = (
  manageMembers = false,
): readonly Capability[] => [
  { key: "manage_members", allowed_for_me: manageMembers },
  { key: "create_connectors", allowed_for_me: true },
];

export type AccessFixture = Readonly<{
  members?: readonly Member[];
  invitations?: readonly Record<string, unknown>[];
  roles?: readonly Record<string, unknown>[];
  groups?: readonly Record<string, unknown>[];
  capabilities?: readonly Capability[];
  /** Every request with its JSON body: "POST /api/v1/unstract/org-1/users/invite/ {…}". */
  seen?: string[];
  /** The path of every GET: "/api/v1/unstract/org-1/invitation/". */
  reads?: string[];
}>;

const body = async (request: Request): Promise<string> => {
  const text = await request.text();
  return text ? ` ${text}` : "";
};

/** Handlers for every Access read, recording writes in `seen` and answering them with success. */
export function accessHandlers(
  session: TestSession,
  {
    members = accessMembers,
    invitations = accessInvitations(),
    roles = ossRoles,
    groups = accessGroups(),
    capabilities = allCapabilities(),
    seen = [],
    reads = [],
  }: AccessFixture = {},
) {
  const path = (p: `/${string}`) => apiPath(session, p);
  const record = async (request: Request) => {
    const url = new URL(request.url);
    seen.push(`${request.method} ${url.pathname}${await body(request)}`);
  };
  return [
    // Records every read, then falls through to the handler that answers it.
    http.get(path("/*"), ({ request }) => {
      reads.push(new URL(request.url).pathname);
    }),
    http.get(path("/users/"), () =>
      HttpResponse.json({ message: "success", members }),
    ),
    http.get(path("/invitation/"), () =>
      HttpResponse.json({ message: "success", members: invitations }),
    ),
    http.get(path("/roles"), () =>
      HttpResponse.json({ message: "success", members: roles }),
    ),
    http.get(path("/organization/capabilities/"), () =>
      HttpResponse.json({ capabilities }),
    ),
    http.get(path("/groups/"), () => HttpResponse.json(groups)),
    http.get(path("/groups/:id/members/"), ({ params }) =>
      HttpResponse.json(accessGroupMembers[Number(params.id)] ?? []),
    ),
    http.get(path("/groups/:id/resources/"), ({ params }) =>
      HttpResponse.json(accessGroupResources[Number(params.id)] ?? []),
    ),
    http.post(path("/users/invite/"), async ({ request }) => {
      const copy = request.clone();
      await record(request);
      const { users } = (await copy.json()) as {
        users: { email: string }[];
      };
      return HttpResponse.json({
        message: users.map(({ email }) => ({
          email,
          status: "success",
          message: "User invitation successful.",
        })),
      });
    }),
    http.post(path("/users/role/"), async ({ request }) => {
      await record(request);
      return HttpResponse.json({ status: "success", message: "success" });
    }),
    http.delete(path("/users/"), async ({ request }) => {
      await record(request);
      return HttpResponse.json({ status: "success", message: "success" });
    }),
    http.delete(path("/invitation/:id/"), async ({ request }) => {
      await record(request);
      return new HttpResponse(null, { status: 204 });
    }),
    http.post(path("/groups/"), async ({ request }) => {
      await record(request);
      return HttpResponse.json({}, { status: 201 });
    }),
    http.patch(path("/groups/:id/"), async ({ request }) => {
      await record(request);
      return HttpResponse.json({});
    }),
    http.delete(path("/groups/:id/"), async ({ request }) => {
      await record(request);
      return new HttpResponse(null, { status: 204 });
    }),
    http.post(path("/groups/:id/members/"), async ({ request }) => {
      await record(request);
      return HttpResponse.json({ added_user_ids: [] }, { status: 201 });
    }),
    http.delete(path("/groups/:id/members/:userId/"), async ({ request }) => {
      await record(request);
      return new HttpResponse(null, { status: 204 });
    }),
  ];
}
