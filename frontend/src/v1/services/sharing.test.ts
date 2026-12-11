import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  mockApi,
} from "@v1/test";
import {
  accessFixture,
  directoryHandlers,
  shareAccess,
} from "@v1/test/fixtures/sharing";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { setOrganizationId } from "./context";
import {
  listGroups,
  listOrgMembers,
  type ShareAdapter,
  shareAdapters,
  sharingKeys,
  toShareAccess,
} from "./sharing";

beforeEach(() => setOrganizationId(DEFAULT_SESSION.organization.id));
afterEach(() => setOrganizationId(null));

const path = (p: `/${string}`) => apiPath(DEFAULT_SESSION, p);

describe("the organisation directory", () => {
  it("reads members with their flags, ids as strings", async () => {
    mockApi(...directoryHandlers(DEFAULT_SESSION));
    const members = await listOrgMembers();
    expect(members[0]).toEqual({
      id: "1",
      email: "ada@example.com",
      isAdmin: false,
      isServiceAccount: false,
    });
    expect(members.find((m) => m.id === "4")?.isAdmin).toBe(true);
    expect(members.find((m) => m.id === "5")?.isServiceAccount).toBe(true);
  });

  it("reads groups with their member counts", async () => {
    mockApi(...directoryHandlers(DEFAULT_SESSION));
    expect(await listGroups()).toEqual([
      { id: 11, name: "Platform team", memberCount: 24 },
      { id: 12, name: "Finance", memberCount: 1 },
    ]);
  });

  it("counts a group with no count as empty", async () => {
    mockApi(
      http.get(path("/groups/"), () =>
        HttpResponse.json([{ id: 1, name: "New" }]),
      ),
    );
    expect(await listGroups()).toEqual([
      { id: 1, name: "New", memberCount: 0 },
    ]);
  });

  it("rejects replies of the wrong shape", async () => {
    mockApi(
      http.get(path("/users/"), () => HttpResponse.json({ message: "ok" })),
      http.get(path("/groups/"), () => HttpResponse.json({ results: [] })),
    );
    await expect(listOrgMembers()).rejects.toThrow(TypeError);
    await expect(listGroups()).rejects.toThrow(TypeError);
  });
});

describe("toShareAccess", () => {
  it("reads every resource's access reply the same way", () => {
    expect(toShareAccess(accessFixture)).toEqual(shareAccess);
  });

  it("takes the creator as an object, an id or nothing", () => {
    expect(toShareAccess({ created_by: 7 }).createdBy).toBe("7");
    expect(toShareAccess({ created_by: "8" }).createdBy).toBe("8");
    expect(toShareAccess({ created_by: null }).createdBy).toBeNull();
    expect(toShareAccess({}).createdBy).toBeNull();
  });

  it("finds a pipeline's creator, sent as a username, by e-mail", () => {
    expect(
      toShareAccess({
        ...accessFixture,
        created_by: "grace",
        created_by_email: "grace@example.com",
      }).createdBy,
    ).toBe("2");
  });

  it("treats missing lists as empty and a username-only user as having no email", () => {
    expect(
      toShareAccess({
        shared_users: [{ id: 3, username: "linus" }],
        shared_groups: null,
        co_owners: null,
      }),
    ).toEqual({
      owners: [],
      sharedUsers: [{ id: "3", email: null }],
      sharedGroups: [],
      sharedToOrg: false,
      createdBy: null,
    });
  });
});

/** Where each adapter reads, shares and changes owners, as v0 calls them. */
const PATHS: readonly (readonly [
  keyof typeof shareAdapters,
  `/${string}`,
  `/${string}`,
])[] = [
  ["adapter", "/adapter/users/r-1/", "/adapter/r-1/"],
  ["connector", "/connector/users/r-1/", "/connector/r-1/"],
  ["promptStudio", "/prompt-studio/users/r-1", "/prompt-studio/r-1/"],
  ["workflow", "/workflow/r-1/users/", "/workflow/r-1/"],
  ["pipeline", "/pipeline/r-1/users/", "/pipeline/r-1/"],
  ["apiDeployment", "/api/deployment/r-1/users/", "/api/deployment/r-1/"],
];

describe.each(PATHS)("shareAdapters.%s", (key, accessPath, base) => {
  const adapter: ShareAdapter = shareAdapters[key];

  it("reads the access list", async () => {
    mockApi(http.get(path(accessPath), () => HttpResponse.json(accessFixture)));
    expect(await adapter.getAccess("r-1")).toEqual(shareAccess);
  });

  it("shares only the axes given, with numeric user ids", async () => {
    const bodies: unknown[] = [];
    mockApi(
      http.post(path(`${base}share/`), async ({ request }) => {
        bodies.push(await request.json());
        return new HttpResponse(null, { status: 200 });
      }),
    );
    await adapter.share("r-1", { sharedUsers: ["3", "6"] });
    await adapter.share("r-1", { sharedGroups: [11], sharedToOrg: true });
    expect(bodies).toEqual([
      { shared_users: [3, 6] },
      { shared_groups: [11], shared_to_org: true },
    ]);
  });

  it("adds and removes a co-owner", async () => {
    const calls: string[] = [];
    mockApi(
      http.post(path(`${base}owners/`), async ({ request }) => {
        calls.push(`add ${JSON.stringify(await request.json())}`);
        return HttpResponse.json({ id: "r-1", co_owners: [] });
      }),
      http.delete(path(`${base}owners/2/`), () => {
        calls.push("remove 2");
        return new HttpResponse(null, { status: 204 });
      }),
    );
    await adapter.addOwner("r-1", "2");
    await adapter.removeOwner("r-1", "2");
    expect(calls).toEqual(['add {"user_id":2}', "remove 2"]);
  });
});

it("keys each resource's access list apart, under the organisation", () => {
  expect(sharingKeys.access("adapter", "r-1")).toEqual([
    "org-1",
    "sharing",
    "access",
    "adapter",
    "r-1",
  ]);
  expect(sharingKeys.access("workflow", "r-1")).not.toEqual(
    sharingKeys.access("adapter", "r-1"),
  );
});
