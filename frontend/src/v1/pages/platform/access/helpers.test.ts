import { describe, expect, it } from "vitest";
import { grantsSummary, namesPreview } from "./groups/resources";
import {
  age,
  formatDate,
  type InvitedRow,
  invitationsBanner,
  isEmail,
  type MemberRow,
  membersBanner,
  splitEmails,
} from "./model";
import { memberProducts } from "./products";
import {
  assignableRoles,
  defaultRole,
  roleDescription,
  roleName,
  roleValue,
} from "./roles";

const NOW = Date.parse("2026-12-15T12:00:00Z");

const invite = (id: string, status: InvitedRow["status"]): InvitedRow => ({
  kind: "invitation",
  key: `invite:${id}`,
  id,
  email: `${id}@example.com`,
  name: id,
  sentAt: "2026-12-14T12:00:00Z",
  expiresAt: "2026-12-21T12:00:00Z",
  status,
});

describe("model", () => {
  it("says how long ago, down to moments", () => {
    expect(age("2026-12-15T09:00:00Z", NOW)).toBe("3 hours");
    expect(age("2026-12-15T11:59:00Z", NOW)).toBe("1 minute");
    expect(age("2026-12-15T11:59:59Z", NOW)).toBe("moments");
    // A clock ahead of the server's never reads as negative.
    expect(age("2026-12-16T12:00:00Z", NOW)).toBe("moments");
  });

  it("formats dates, with a dash for one that does not parse", () => {
    expect(formatDate("2026-04-04T10:00:00Z")).toBe("4 Apr 2026");
    expect(formatDate("not a date")).toBe("—");
  });

  it("words one admin, one ungrouped member and one invitation in the singular", () => {
    const rows: MemberRow[] = [
      {
        kind: "member",
        key: "user:1",
        id: "1",
        email: "ada@example.com",
        name: "ada",
        role: "admin",
        isAdmin: true,
        groups: [],
        status: "active",
      },
      invite("one", "invited"),
    ];
    expect(membersBanner(rows, NOW)).toEqual({
      title: "1 of 1 member is an admin",
      detail:
        "1 member belongs to no group · 1 invitation has been pending for 1 day",
    });
  });

  it("words the invitations banner for none, one and many expired", () => {
    expect(invitationsBanner([invite("a", "invited")])).toEqual({
      title: "1 invitation is still unanswered",
      detail: "Each one shows as Invited until its link is used.",
    });
    expect(invitationsBanner([invite("a", "expired")]).detail).toBe(
      "Its link has expired, so it can no longer be used.",
    );
    expect(
      invitationsBanner([invite("a", "expired"), invite("b", "expired")])
        .detail,
    ).toBe("2 links have expired, so those can no longer be used.");
  });

  it("splits pasted addresses and checks each", () => {
    expect(splitEmails(" a@x.io,b@x.io;\nc@x.io  ")).toEqual([
      "a@x.io",
      "b@x.io",
      "c@x.io",
    ]);
    expect(isEmail("a@x.io")).toBe(true);
    expect(isEmail("a@x")).toBe(false);
    expect(isEmail("a b@x.io")).toBe(false);
  });
});

describe("roles", () => {
  const roles = [
    { id: "r1", name: "unstract_admin", description: "Admin role" },
    { id: "r2", name: "unstract_user", description: "User role" },
    { id: "r3", name: "unstract_supervisor", description: "Supervises" },
  ];

  it("names roles it does not know from their identifier", () => {
    expect(roleName("unstract_supervisor")).toBe("Supervisor");
    expect(roleName("data_steward")).toBe("Data steward");
    expect(roleName("unstract_")).toBe("unstract_");
  });

  it("uses the design's words for admin and member, the provider's otherwise", () => {
    expect(roleDescription(roles[2])).toBe("Supervises");
    expect(roleDescription(roles[0])).not.toBe("Admin role");
  });

  it("gives a member only member roles, and defaults to the member role", () => {
    expect(assignableRoles(roles, false).map((r) => r.name)).toEqual([
      "unstract_user",
    ]);
    expect(assignableRoles(roles, true)).toHaveLength(3);
    expect(defaultRole(roles)?.name).toBe("unstract_user");
    expect(defaultRole([roles[2]])?.name).toBe("unstract_supervisor");
    expect(roleValue(roles[0])).toBe("r1");
    expect(roleValue({ id: null, name: "admin", description: "" })).toBe(
      "admin",
    );
  });
});

describe("group resources", () => {
  it("names kinds it does not know from their identifier", () => {
    expect(
      grantsSummary([
        { kind: "workflow", id: "1", name: "A" },
        { kind: "notebook_thing" as "workflow", id: "2", name: "B" },
        { kind: "notebook_thing" as "workflow", id: "3", name: "C" },
      ]),
    ).toBe("1 workflow · 2 notebook things");
    expect(grantsSummary([])).toBe("Nothing yet");
  });

  it("previews names, counting the rest", () => {
    expect(namesPreview(["a", "b", "c", "d", "e"])).toBe("a · b · c · 2 more");
    expect(namesPreview(["a"])).toBe("a");
  });
});

describe("products", () => {
  it("gives a joined member every product, an invitation none", () => {
    const access = {
      products: ["flow", "llmwhisperer"] as const,
      apiHubUrl: null,
    };
    expect(memberProducts(access, true)).toEqual(["flow", "llmwhisperer"]);
    expect(memberProducts(access, false)).toEqual([]);
  });
});
