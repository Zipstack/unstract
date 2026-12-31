import type { OrgGroup, OrgMember, ShareAccess } from "@v1/services/sharing";
import { shareAccess } from "@v1/test/fixtures/sharing";
import { describe, expect, it } from "vitest";
import {
  ADMIN_VIEWER_HINT,
  accessRows,
  addPrincipals,
  canDropOwner,
  draftFrom,
  groupValue,
  memberCountText,
  nameFromEmail,
  parsePrincipal,
  planChanges,
  promoteToOwner,
  removeGroup,
  removeOwner,
  removeViewer,
  setOrgShare,
  userValue,
} from "./draft";

const member = (id: string, email: string, isAdmin = false): OrgMember => ({
  id,
  email,
  isAdmin,
  isServiceAccount: false,
});

const MEMBERS: readonly OrgMember[] = [
  member("1", "ada@example.com"),
  member("2", "grace@example.com"),
  member("3", "linus@example.com"),
  member("4", "root@example.com", true),
  member("6", "margaret@example.com"),
];
const MEMBER_IDS = new Set(MEMBERS.map((m) => m.id));
const GROUPS: readonly OrgGroup[] = [
  { id: 11, name: "Platform team", memberCount: 24 },
  { id: 12, name: "Finance", memberCount: 1 },
];
const SELF = "1";

describe("principal values", () => {
  it("round-trips users and groups", () => {
    expect(parsePrincipal(userValue("7"))).toEqual({ kind: "user", id: "7" });
    expect(parsePrincipal(groupValue(11))).toEqual({ kind: "group", id: 11 });
  });

  it("rejects anything else", () => {
    expect(parsePrincipal("user:")).toBeNull();
    expect(parsePrincipal("group:abc")).toBeNull();
    expect(parsePrincipal("team:1")).toBeNull();
  });
});

describe("the draft", () => {
  const draft = draftFrom(shareAccess);

  it("starts from the access list", () => {
    expect(draft).toEqual({
      owners: ["1", "2"],
      viewers: ["3"],
      groups: [11],
      sharedToOrg: false,
    });
  });

  it("never lists an owner as a viewer too", () => {
    const both: ShareAccess = {
      ...shareAccess,
      sharedUsers: [{ id: "2", email: "grace@example.com" }],
    };
    expect(draftFrom(both).viewers).toEqual([]);
  });

  it("adds picked people as viewers and picked groups, skipping anyone listed", () => {
    expect(
      addPrincipals(draft, [
        userValue("6"),
        userValue("2"),
        userValue("3"),
        groupValue(12),
        groupValue(11),
        "nonsense",
      ]),
    ).toEqual({ ...draft, viewers: ["3", "6"], groups: [11, 12] });
  });

  it("promotes and removes", () => {
    expect(promoteToOwner(draft, "3")).toMatchObject({
      owners: ["1", "2", "3"],
      viewers: [],
    });
    expect(promoteToOwner(draft, "2").owners).toEqual(["1", "2"]);
    expect(removeOwner(draft, "2").owners).toEqual(["1"]);
    expect(removeViewer(draft, "3").viewers).toEqual([]);
    expect(removeGroup(draft, 11).groups).toEqual([]);
    expect(setOrgShare(draft, true).sharedToOrg).toBe(true);
  });
});

describe("the last-owner guard", () => {
  it("lets an owner go while another owner remains", () => {
    const draft = draftFrom(shareAccess);
    expect(canDropOwner(draft, "1", MEMBER_IDS)).toBe(true);
    expect(canDropOwner(draft, "2", MEMBER_IDS)).toBe(true);
  });

  it("keeps the last owner", () => {
    const draft = removeOwner(draftFrom(shareAccess), "2");
    expect(canDropOwner(draft, "1", MEMBER_IDS)).toBe(false);
  });

  it("does not count an owner who has left the organisation", () => {
    const draft = { ...draftFrom(shareAccess), owners: ["1", "99"] };
    expect(canDropOwner(draft, "1", MEMBER_IDS)).toBe(false);
    expect(canDropOwner(draft, "99", MEMBER_IDS)).toBe(true);
  });
});

describe("planChanges", () => {
  const before = draftFrom(shareAccess);

  it("plans nothing for an unchanged draft", () => {
    expect(planChanges(shareAccess, before, SELF)).toEqual([]);
    expect(
      planChanges(shareAccess, { ...before, viewers: ["3"] }, SELF),
    ).toEqual([]);
  });

  it("leaves out an admin added at Can use, but keeps one already shared with", () => {
    const admins = new Set(["4"]);
    const withAdmin = addPrincipals(before, [userValue("4")]);
    expect(planChanges(shareAccess, withAdmin, SELF, admins)).toEqual([]);
    expect(
      planChanges(shareAccess, promoteToOwner(withAdmin, "4"), SELF, admins),
    ).toEqual([{ kind: "addOwner", userId: "4" }]);
    const shared: ShareAccess = {
      ...shareAccess,
      sharedUsers: [{ id: "4", email: "root@example.com" }],
    };
    expect(
      planChanges(shared, removeViewer(draftFrom(shared), "4"), SELF, admins),
    ).toEqual([{ kind: "share", update: { sharedUsers: [] } }]);
  });

  it("sends only the axes that changed", () => {
    expect(planChanges(shareAccess, setOrgShare(before, true), SELF)).toEqual([
      { kind: "share", update: { sharedToOrg: true } },
    ]);
    expect(
      planChanges(shareAccess, addPrincipals(before, [groupValue(12)]), SELF),
    ).toEqual([{ kind: "share", update: { sharedGroups: [11, 12] } }]);
    expect(planChanges(shareAccess, removeViewer(before, "3"), SELF)).toEqual([
      { kind: "share", update: { sharedUsers: [] } },
    ]);
  });

  it("promotes before sharing, which drops the promoted viewer", () => {
    expect(planChanges(shareAccess, promoteToOwner(before, "3"), SELF)).toEqual(
      [
        { kind: "addOwner", userId: "3" },
        { kind: "share", update: { sharedUsers: [] } },
      ],
    );
  });

  it("adds owners first and removes the caller last", () => {
    const draft = removeOwner(
      removeOwner(promoteToOwner(setOrgShare(before, true), "3"), SELF),
      "2",
    );
    expect(planChanges(shareAccess, draft, SELF)).toEqual([
      { kind: "addOwner", userId: "3" },
      { kind: "removeOwner", userId: "2" },
      { kind: "share", update: { sharedUsers: [], sharedToOrg: true } },
      { kind: "removeOwner", userId: SELF },
    ]);
  });
});

describe("accessRows", () => {
  const sources = {
    access: shareAccess,
    members: MEMBERS,
    groups: GROUPS,
    selfId: SELF,
  };

  it("lists the creator, co-owners, people, then groups", () => {
    const rows = accessRows(draftFrom(shareAccess), sources);
    expect(rows.map((r) => [r.role, r.name, r.detail, r.isSelf])).toEqual([
      ["owner", "ada", "ada@example.com", true],
      ["co-owner", "grace", "grace@example.com", false],
      ["viewer", "linus", "linus@example.com", false],
      ["group", "Platform team", "24 members", false],
    ]);
  });

  it("puts the creator first whatever the order", () => {
    const access = { ...shareAccess, createdBy: "2" };
    const rows = accessRows(draftFrom(access), { ...sources, access });
    expect(rows.slice(0, 2).map((r) => [r.id, r.role])).toEqual([
      ["2", "owner"],
      ["1", "co-owner"],
    ]);
  });

  it("lists owners only when the whole organisation has it", () => {
    const rows = accessRows(setOrgShare(draftFrom(shareAccess), true), sources);
    expect(rows.map((r) => r.role)).toEqual(["owner", "co-owner"]);
  });

  it("lists an admin added to the people, so they can be made co-owner", () => {
    const draft = addPrincipals(draftFrom(shareAccess), [userValue("4")]);
    expect(draft.viewers).toContain("4");
    const row = accessRows(draft, sources).find((r) => r.id === "4");
    expect(row?.role).toBe("viewer");
    expect(row?.detail).toBe(ADMIN_VIEWER_HINT);
  });

  it("shows an admin already shared with by e-mail, not the hint", () => {
    const access: ShareAccess = {
      ...shareAccess,
      sharedUsers: [{ id: "4", email: "root@example.com" }],
    };
    const rows = accessRows(draftFrom(access), { ...sources, access });
    expect(rows.find((r) => r.id === "4")?.detail).toBe("root@example.com");
  });

  it("names people and groups the directory no longer holds", () => {
    const access: ShareAccess = {
      ...shareAccess,
      sharedUsers: [
        { id: "3", email: "linus@example.com" },
        { id: "8", email: "gone@example.com" },
        { id: "9", email: null },
      ],
      sharedGroups: [{ id: 30, name: "Old team" }],
    };
    const draft = addPrincipals(draftFrom(access), [groupValue(31)]);
    const rows = accessRows(draft, { ...sources, access });
    expect(rows.slice(3).map((r) => [r.name, r.detail])).toEqual([
      ["gone", "No longer in the organisation"],
      ["User 9", "No longer in the organisation"],
      ["Old team", "Group"],
      ["Group 31", "Group"],
    ]);
  });

  it("marks a departed owner by membership, not by a missing e-mail", () => {
    const access: ShareAccess = {
      ...shareAccess,
      owners: [...shareAccess.owners, { id: "8", email: "gone@example.com" }],
    };
    const rows = accessRows(draftFrom(access), { ...sources, access });
    expect(rows.find((r) => r.id === "8")).toMatchObject({
      name: "gone",
      email: "gone@example.com",
      detail: "No longer in the organisation",
    });
    expect(rows.find((r) => r.id === "2")?.detail).toBe("grace@example.com");
  });
});

it("words names and counts", () => {
  expect(nameFromEmail("ada@example.com")).toBe("ada");
  expect(nameFromEmail("ada")).toBe("ada");
  expect(memberCountText(1)).toBe("1 member");
  expect(memberCountText(3)).toBe("3 members");
});
