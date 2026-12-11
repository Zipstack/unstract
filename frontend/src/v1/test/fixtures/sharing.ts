/* Fixtures for services/sharing, typed against its contract. */

import type {
  RawAccess,
  RawGroup,
  RawMember,
  ShareAccess,
} from "@v1/services/sharing";
import { apiPath, HttpResponse, http, type TestSession } from "@v1/test";

/** Ada (id 1) is the default test session's user. */
export const memberFixtures = [
  { id: "1", email: "ada@example.com", is_admin: false },
  { id: "2", email: "grace@example.com", is_admin: false },
  { id: "3", email: "linus@example.com", is_admin: false },
  { id: "4", email: "root@example.com", is_admin: true },
  { id: "5", email: "etl-bot@example.com", is_service_account: true },
  { id: "6", email: "margaret@example.com", is_admin: false },
] satisfies RawMember[];

export const groupFixtures = [
  { id: 11, name: "Platform team", member_count: 24 },
  { id: 12, name: "Finance", member_count: 1 },
] satisfies RawGroup[];

/** Ada created it; Grace co-owns it; Linus and the Platform team can use it. */
export const accessFixture = {
  created_by: { id: 1, username: "ada" },
  co_owners: [
    { id: 1, email: "ada@example.com" },
    { id: 2, email: "grace@example.com" },
  ],
  shared_users: [{ id: 3, email: "linus@example.com" }],
  shared_groups: [{ id: 11, name: "Platform team" }],
  shared_to_org: false,
} satisfies RawAccess;

/** Ada is its only owner. */
export const soleOwnerFixture = {
  created_by: 1,
  co_owners: [{ id: 1, email: "ada@example.com" }],
  shared_users: [],
  shared_groups: [],
  shared_to_org: false,
} satisfies RawAccess;

/** `accessFixture` as `toShareAccess` reads it. */
export const shareAccess: ShareAccess = {
  owners: [
    { id: "1", email: "ada@example.com" },
    { id: "2", email: "grace@example.com" },
  ],
  sharedUsers: [{ id: "3", email: "linus@example.com" }],
  sharedGroups: [{ id: 11, name: "Platform team" }],
  sharedToOrg: false,
  createdBy: "1",
};

/** Answers `GET users/` and `GET groups/` with the fixtures. */
export function directoryHandlers(session: TestSession) {
  return [
    http.get(apiPath(session, "/users/"), () =>
      HttpResponse.json({ message: "success", members: memberFixtures }),
    ),
    http.get(apiPath(session, "/groups/"), () =>
      HttpResponse.json(groupFixtures),
    ),
  ];
}
