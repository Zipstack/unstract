import { screen, waitFor, within } from "@testing-library/react";
import { ConfirmHost } from "@v1/components/ui/dialog";
import { ANSWER_GUARD_MS } from "@v1/components/ui/dialog/ConfirmHost";
import { Toaster } from "@v1/components/ui/feedback";
import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  makeSession,
  mockApi,
  renderV1,
} from "@v1/test";
import {
  type AccessFixture,
  accessHandlers,
  allCapabilities,
  cloudMembers,
  cloudRoles,
} from "@v1/test/fixtures/access";
import { useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AccessTab, type AccessTabProps } from "./AccessTab";

const build = vi.hoisted(() => ({ distribution: "cloud" as string }));
vi.mock("./distribution", () => ({
  accessDistribution: () => build.distribution,
}));

beforeEach(() => {
  build.distribution = "cloud";
  vi.useFakeTimers({ toFake: ["Date"], shouldAdvanceTime: true });
});
afterEach(() => {
  vi.useRealTimers();
});

// A confirm ignores answers in its first 400 ms.
const passGuard = () => vi.setSystemTime(Date.now() + ANSWER_GUARD_MS);

const MEMBER = makeSession({
  role: "user",
  user: { id: "3", email: "kevin@example.com" },
});

function Location() {
  const { search } = useLocation();
  return <output data-testid="location">{search}</output>;
}

function setup(
  options: AccessFixture & {
    route?: string;
    permissions?: AccessTabProps["permissions"];
  } = {},
  session = DEFAULT_SESSION,
) {
  const seen: string[] = [];
  const reads: string[] = [];
  mockApi(...accessHandlers(session, { ...options, seen, reads }));
  const view = renderV1(
    <>
      <AccessTab permissions={options.permissions} />
      <Location />
      <ConfirmHost />
      <Toaster />
    </>,
    { session, route: options.route ?? "/" },
  );
  return { ...view, seen, reads };
}

const table = (name = "Members") => screen.findByRole("table", { name });
const row = (text: string, name = "Members") =>
  waitFor(() => {
    const found = within(screen.getByRole("table", { name }))
      .getAllByRole("row")
      .find((r) => r.textContent?.includes(text));
    if (!found) {
      throw new Error(`No row with ${text}`);
    }
    return found;
  });
const location = () => screen.getByTestId("location").textContent;

async function rowAction(
  user: ReturnType<typeof setup>["user"],
  text: string,
  action: string,
) {
  const target = await row(text);
  await user.click(within(target).getByRole("button", { name: /Actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: action }));
}

describe("Members", () => {
  it("lists people and invitations, without service accounts, and sums them up", async () => {
    const { container } = setup();
    await waitFor(async () =>
      expect(within(await table()).getAllByRole("row")).toHaveLength(7),
    );
    expect(screen.queryByText("key-bot@example.com")).toBeNull();
    const banner = screen.getByTestId("access-members-banner");
    expect(banner).toHaveTextContent("2 of 4 members are admins");
    expect(banner).toHaveTextContent(
      "3 members belong to no group · 2 invitations pending, the oldest for 21 days",
    );
    expect(within(await row("arun@")).getByText("QA")).toBeVisible();
    expect(
      within(await row("harini@")).getByText("Link expired"),
    ).toBeVisible();
    expect(
      within(await row("wilson@")).getByText("Invited · 2 days"),
    ).toBeVisible();
    expect(within(await row("kevin@")).getByText("Active")).toBeVisible();
    expect(screen.getByRole("radio", { name: "Members 4" })).toBeChecked();
    await expect(container).toHaveNoA11yViolations();
  });

  it("Review admins narrows the list to admins", async () => {
    const { user } = setup();
    await user.click(
      await screen.findByRole("button", { name: "Review admins" }),
    );
    await waitFor(async () =>
      expect(within(await table()).getAllByRole("row")).toHaveLength(3),
    );
    expect(location()).toContain("role=admin");
  });

  it("filters to invitations with their own banner and a Sent column", async () => {
    setup({ route: "/?status=invited" });
    const banner = await screen.findByTestId("access-members-banner");
    expect(banner).toHaveTextContent("2 invitations are still unanswered");
    expect(banner).toHaveTextContent(
      "One link has expired, so that one can no longer be used.",
    );
    expect(
      within(await row("wilson@")).getByText("sent 2 days ago"),
    ).toBeVisible();
    expect(screen.queryByText("grace@example.com")).toBeNull();
  });

  it("shows people in no group from Assign members' filter", async () => {
    setup({ route: "/?group=none" });
    await waitFor(async () =>
      expect(within(await table()).getAllByRole("row")).toHaveLength(4),
    );
    expect(screen.queryByText("arun@example.com")).toBeNull();
  });

  it("says no member matches, and offers to clear or invite", async () => {
    const { user } = setup({ route: "/?q=nobody%40example.com" });
    expect(
      await screen.findByText("No member matches “nobody@example.com”"),
    ).toBeVisible();
    expect(
      screen.getByText(/across all 6 members, invited ones included/),
    ).toBeVisible();
    await user.click(
      screen.getByRole("button", { name: "Invite nobody@example.com" }),
    );
    const drawer = await screen.findByTestId("access-invite");
    expect(within(drawer).getByText("nobody@example.com")).toBeVisible();
    expect(location()).toContain("invite=1");
  });

  it("Clear search brings everyone back", async () => {
    const { user } = setup({ route: "/?q=zzz" });
    await user.click(
      await screen.findByRole("button", { name: "Clear search" }),
    );
    await waitFor(async () =>
      expect(within(await table()).getAllByRole("row")).toHaveLength(7),
    );
  });

  it("shows a member the list read-only, with no invitations and no actions", async () => {
    const { reads } = setup({}, MEMBER);
    expect(await screen.findByTestId("platform-read-only")).toBeVisible();
    await waitFor(async () =>
      expect(within(await table()).getAllByRole("row")).toHaveLength(5),
    );
    expect(screen.queryByRole("button", { name: "Invite people" })).toBeNull();
    expect(screen.queryByText("wilson@example.com")).toBeNull();
    // The table keeps the actions column; a row with nothing to offer has it disabled.
    expect(
      within(await row("arun@")).getByRole("button", { name: /Actions for/ }),
    ).toBeDisabled();
    // Invitations are not even asked for: the backend would refuse.
    expect(reads).not.toContain("/api/v1/unstract/org-1/invitation/");
    expect(reads).toContain("/api/v1/unstract/org-1/users/");
  });

  it("leaves invitations and removal out in OSS", async () => {
    build.distribution = "oss";
    const { user, reads } = setup();
    await row("kevin@");
    expect(screen.queryByRole("button", { name: "Invite people" })).toBeNull();
    expect(screen.queryByText("wilson@example.com")).toBeNull();
    const target = await row("kevin@");
    await user.click(
      within(target).getByRole("button", { name: /Actions for/ }),
    );
    expect(
      await screen.findByRole("menuitem", { name: "Change role" }),
    ).toBeVisible();
    expect(
      screen.queryByRole("menuitem", { name: "Remove from organisation" }),
    ).toBeNull();
    // OSS's auth service has no invitations: they are not asked for.
    expect(reads).not.toContain("/api/v1/unstract/org-1/invitation/");
  });

  it("lets a member the organisation trusts invite, as a member only", async () => {
    const { user, seen } = setup(
      {
        capabilities: allCapabilities(true),
        roles: cloudRoles,
        members: cloudMembers,
      },
      MEMBER,
    );
    await user.click(
      await screen.findByRole("button", { name: "Invite people" }),
    );
    const drawer = await screen.findByTestId("access-invite");
    await user.type(
      within(drawer).getByRole("textbox", { name: "Email addresses" }),
      "new@example.com ",
    );
    expect(within(drawer).queryByText("Role")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Send 1 invite" }));
    await screen.findByText("1 invitation sent");
    expect(seen).toEqual([
      `POST /api/v1/unstract/org-1/users/invite/ {"users":[{"email":"new@example.com","role":"unstract_user"}]}`,
    ]);
    // A member's own row, and an admin's, have nothing to offer them.
    expect(
      within(await row("grace@")).getByRole("button", { name: /Actions for/ }),
    ).toBeDisabled();
    expect(
      within(await row("kevin@")).getByRole("button", { name: /Actions for/ }),
    ).toBeDisabled();
    // Another member: Change role only.
    await user.click(
      within(await row("arun@")).getByRole("button", { name: /Actions for/ }),
    );
    expect(
      await screen.findByRole("menuitem", { name: "Change role" }),
    ).toBeVisible();
    expect(
      screen.queryByRole("menuitem", { name: "Manage groups" }),
    ).toBeNull();
    expect(
      screen.queryByRole("menuitem", { name: "Remove from organisation" }),
    ).toBeNull();
  });
});

describe("Invite people", () => {
  it("invites two people with the role picked, in one request", async () => {
    const { user, seen } = setup();
    await user.click(
      await screen.findByRole("button", { name: "Invite people" }),
    );
    const drawer = await screen.findByTestId("access-invite");
    const input = within(drawer).getByRole("textbox", {
      name: "Email addresses",
    });
    await user.type(input, "deepa@example.com, li@example.com{Enter}");
    expect(within(drawer).getByText("deepa@example.com")).toBeVisible();
    await user.click(within(drawer).getByRole("radio", { name: "Admin" }));
    await user.click(screen.getByRole("button", { name: "Send 2 invites" }));
    expect(await screen.findByText("2 invitations sent")).toBeVisible();
    expect(seen).toContain(
      `POST /api/v1/unstract/org-1/users/invite/ {"users":[{"email":"deepa@example.com","role":"admin"},{"email":"li@example.com","role":"admin"}]}`,
    );
    await waitFor(() =>
      expect(screen.queryByTestId("access-invite")).toBeNull(),
    );
    expect(location()).not.toContain("invite=1");
  });

  it("invites by role name where the identity provider has ids", async () => {
    const { user, seen } = setup({
      roles: cloudRoles,
      members: cloudMembers,
      route: "/?invite=1",
    });
    const drawer = await screen.findByTestId("access-invite");
    await user.type(
      within(drawer).getByRole("textbox", { name: "Email addresses" }),
      "new@example.com ",
    );
    await user.click(
      await within(drawer).findByRole("radio", { name: "Admin" }),
    );
    await user.click(screen.getByRole("button", { name: "Send 1 invite" }));
    await screen.findByText("1 invitation sent");
    expect(seen).toEqual([
      `POST /api/v1/unstract/org-1/users/invite/ {"users":[{"email":"new@example.com","role":"unstract_admin"}]}`,
    ]);
  });

  it("says when the roles could not be loaded, and retries them", async () => {
    const { user } = setup({ route: "/?invite=1" });
    mockApi(
      http.get(apiPath(DEFAULT_SESSION, "/roles"), () =>
        HttpResponse.json({ detail: "down" }, { status: 500 }),
      ),
    );
    const alert = await screen.findByTestId("access-roles-unavailable");
    expect(alert).toHaveTextContent("Could not load the roles");
    mockApi(
      http.get(apiPath(DEFAULT_SESSION, "/roles"), () =>
        HttpResponse.json({
          members: [
            { id: null, name: "user" },
            { id: null, name: "admin" },
          ],
        }),
      ),
    );
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(screen.queryByTestId("access-roles-unavailable")).toBeNull(),
    );
  });

  it("reports people already here inline and does not send to them", async () => {
    const { user, seen } = setup({ route: "/?invite=1" });
    const drawer = await screen.findByTestId("access-invite");
    await user.type(
      within(drawer).getByRole("textbox", { name: "Email addresses" }),
      "kevin@example.com wilson@example.com new@example.com ",
    );
    expect(
      within(drawer).getByTestId("access-invite-already"),
    ).toHaveTextContent(
      "kevin@example.com (already a member), wilson@example.com (already invited)",
    );
    await user.click(screen.getByRole("button", { name: "Send 1 invite" }));
    await screen.findByText("1 invitation sent");
    expect(seen, seen.join("\n")).toContain(
      `POST /api/v1/unstract/org-1/users/invite/ {"users":[{"email":"new@example.com","role":"user"}]}`,
    );
  });

  it("refuses an address that is not one, before sending", async () => {
    const { user, seen } = setup({ route: "/?invite=1" });
    const drawer = await screen.findByTestId("access-invite");
    await user.type(
      within(drawer).getByRole("textbox", { name: "Email addresses" }),
      "not-an-address{Enter}",
    );
    await user.click(screen.getByRole("button", { name: "Send 1 invite" }));
    expect(
      await within(drawer).findByText("Not an e-mail address: not-an-address"),
    ).toBeVisible();
    expect(seen).toEqual([]);
  });

  it("keeps the addresses the backend refused, with its reason", async () => {
    const { user } = setup({ route: "/?invite=1" });
    mockApi(
      http.post(apiPath(DEFAULT_SESSION, "/users/invite/"), () =>
        HttpResponse.json({
          message: [
            { email: "a@example.com", status: "success", message: "ok" },
            {
              email: "b@example.com",
              status: "failed",
              message: "User is already part of current organization",
            },
          ],
        }),
      ),
    );
    const drawer = await screen.findByTestId("access-invite");
    await user.type(
      within(drawer).getByRole("textbox", { name: "Email addresses" }),
      "a@example.com,b@example.com,",
    );
    await user.click(screen.getByRole("button", { name: "Send 2 invites" }));
    expect(
      await within(drawer).findByTestId("access-invite-failed"),
    ).toHaveTextContent(
      "b@example.com: User is already part of current organization",
    );
    expect(within(drawer).queryByText("a@example.com")).toBeNull();
    expect(screen.getByRole("button", { name: "Send 1 invite" })).toBeVisible();
  });
});

describe("Change role", () => {
  it("promotes a member, warning that the organisation gains an admin", async () => {
    const { user, seen } = setup();
    await rowAction(user, "kevin@", "Change role");
    const dialog = await screen.findByTestId("access-change-role");
    expect(within(dialog).getByText("Change kevin’s role")).toBeVisible();
    await user.click(within(dialog).getByRole("radio", { name: /Admin/ }));
    expect(
      within(dialog).getByText("Example Org would have 3 admins"),
    ).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Save role" }));
    expect(await screen.findByText("kevin is now admin")).toBeVisible();
    expect(seen).toContain(
      `POST /api/v1/unstract/org-1/users/role/ {"email":"kevin@example.com","role":"admin"}`,
    );
  });

  it("sends the identity provider's role id where it has one", async () => {
    const { user, seen } = setup({ roles: cloudRoles, members: cloudMembers });
    await rowAction(user, "kevin@", "Change role");
    const dialog = await screen.findByTestId("access-change-role");
    // The current role is picked, and nothing is sent until it changes.
    expect(within(dialog).getByRole("radio", { name: /Member/ })).toBeChecked();
    expect(
      within(dialog).getByRole("button", { name: "Save role" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("radio", { name: /Reviewer/ }),
    ).toBeVisible();
    expect(within(dialog).getByText("Reviews")).toBeVisible();
    expect(
      within(dialog).queryByRole("radio", { name: /Platform/ }),
    ).toBeNull();
    await user.click(within(dialog).getByRole("radio", { name: /Reviewer/ }));
    await user.click(within(dialog).getByRole("button", { name: "Save role" }));
    await screen.findByText("kevin is now reviewer");
    expect(seen).toContain(
      `POST /api/v1/unstract/org-1/users/role/ {"email":"kevin@example.com","role":"rol_R"}`,
    );
  });

  it("will not demote the only admin", async () => {
    const { user, seen } = setup({
      members: [
        {
          id: "1",
          email: "ada@example.com",
          role: "admin",
          is_admin: true,
          is_service_account: false,
        },
      ],
    });
    await rowAction(user, "ada@", "Change role");
    const dialog = await screen.findByTestId("access-change-role");
    await user.click(within(dialog).getByRole("radio", { name: /Member/ }));
    expect(within(dialog).getByTestId("access-last-admin")).toBeVisible();
    expect(
      within(dialog).getByRole("button", { name: "Save role" }),
    ).toBeDisabled();
    expect(seen).toEqual([]);
  });

  it("warns an admin demoting themselves", async () => {
    const { user, seen } = setup();
    await rowAction(user, "ada@", "Change role");
    const dialog = await screen.findByTestId("access-change-role");
    expect(within(dialog).queryByTestId("access-self-demotion")).toBeNull();
    await user.click(within(dialog).getByRole("radio", { name: /Member/ }));
    expect(
      within(dialog).getByTestId("access-self-demotion"),
    ).toHaveTextContent("You would stop being an admin");
    await user.click(within(dialog).getByRole("button", { name: "Save role" }));
    await screen.findByText("ada is now member");
    expect(seen).toEqual([
      `POST /api/v1/unstract/org-1/users/role/ {"email":"ada@example.com","role":"user"}`,
    ]);
  });

  it("shows the backend's reason when it refuses", async () => {
    const { user } = setup();
    mockApi(
      http.post(apiPath(DEFAULT_SESSION, "/users/role/"), () =>
        HttpResponse.json(
          {
            type: "client_error",
            errors: [
              {
                code: "permission_denied",
                detail: "Cannot demote the only admin of the organization",
                attr: null,
              },
            ],
          },
          { status: 403 },
        ),
      ),
    );
    await rowAction(user, "grace@", "Change role");
    const dialog = await screen.findByTestId("access-change-role");
    await user.click(within(dialog).getByRole("radio", { name: /Member/ }));
    await user.click(within(dialog).getByRole("button", { name: "Save role" }));
    expect(
      await within(dialog).findByText(
        "Cannot demote the only admin of the organization",
      ),
    ).toBeVisible();
  });
});

describe("Manage groups", () => {
  it("adds and removes one member's groups", async () => {
    const { user, seen } = setup();
    await rowAction(user, "arun@", "Manage groups");
    const dialog = await screen.findByTestId("access-manage-groups");
    await user.click(within(dialog).getByRole("button", { name: "Remove QA" }));
    await user.click(within(dialog).getByRole("combobox"));
    await user.click(
      await screen.findByRole("option", { name: /Demo \(GTM\)/ }),
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Save groups" }),
    );
    expect(await screen.findByText("arun’s groups saved")).toBeVisible();
    expect(seen).toEqual([
      `POST /api/v1/unstract/org-1/groups/12/members/ {"user_ids":[4]}`,
      "DELETE /api/v1/unstract/org-1/groups/11/members/4/",
    ]);
  });

  it("never removes a group the admin was not shown", async () => {
    const { user, seen, queryClient } = setup();
    await rowAction(user, "arun@", "Manage groups");
    const dialog = await screen.findByTestId("access-manage-groups");
    // Meanwhile someone else adds arun to Demo (GTM), and the list refreshes.
    mockApi(
      http.get(apiPath(DEFAULT_SESSION, "/groups/12/members/"), () =>
        HttpResponse.json([
          { user_id: 4, email: "arun@example.com", is_service_account: false },
        ]),
      ),
    );
    await queryClient.invalidateQueries();
    // The list behind the modal dialog is hidden from the accessibility tree.
    await waitFor(() =>
      expect(
        within(screen.getByRole("table", { name: "Members", hidden: true }))
          .getAllByRole("row", { hidden: true })
          .find((r) => r.textContent?.includes("arun@")),
      ).toHaveTextContent("Demo (GTM)"),
    );
    await user.click(within(dialog).getByRole("button", { name: "Remove QA" }));
    await user.click(
      within(dialog).getByRole("button", { name: "Save groups" }),
    );
    await screen.findByText("arun’s groups saved");
    expect(seen).toEqual([
      "DELETE /api/v1/unstract/org-1/groups/11/members/4/",
    ]);
  });

  it("says how far it got when a change fails", async () => {
    const { user } = setup();
    mockApi(
      http.delete(apiPath(DEFAULT_SESSION, "/groups/:id/members/:u/"), () =>
        HttpResponse.json({ detail: "Nope" }, { status: 500 }),
      ),
    );
    await rowAction(user, "arun@", "Manage groups");
    const dialog = await screen.findByTestId("access-manage-groups");
    await user.click(within(dialog).getByRole("button", { name: "Remove QA" }));
    await user.click(
      within(dialog).getByRole("button", { name: "Save groups" }),
    );
    expect(await within(dialog).findByText("Nothing was saved")).toBeVisible();
  });
});

describe("Remove from organisation", () => {
  it("removes a member after the confirm", async () => {
    const { user, seen } = setup();
    await rowAction(user, "kevin@", "Remove from organisation");
    const dialog = await screen.findByRole("alertdialog", {
      name: "Remove kevin from Example Org?",
    });
    expect(
      within(dialog).getByText(
        "kevin loses access immediately. What they made stays in the organisation.",
      ),
    ).toBeVisible();
    passGuard();
    await user.click(
      within(dialog).getByRole("button", { name: "Remove member" }),
    );
    expect(
      await screen.findByText("kevin removed from Example Org"),
    ).toBeVisible();
    expect(seen).toContain(
      `DELETE /api/v1/unstract/org-1/users/ {"emails":["kevin@example.com"]}`,
    );
  });

  it("removes an admin while another remains", async () => {
    const { user, seen } = setup();
    await rowAction(user, "grace@", "Remove from organisation");
    const dialog = await screen.findByRole("alertdialog", {
      name: "Remove grace from Example Org?",
    });
    passGuard();
    await user.click(
      within(dialog).getByRole("button", { name: "Remove member" }),
    );
    await screen.findByText("grace removed from Example Org");
    expect(seen).toEqual([
      `DELETE /api/v1/unstract/org-1/users/ {"emails":["grace@example.com"]}`,
    ]);
  });

  it("refuses to remove the last admin, saying why", async () => {
    const { user, seen } = setup({
      members: [
        // The list says Grace is the only admin (Ada's own admin role is on her session).
        {
          id: "1",
          email: "ada@example.com",
          role: "user",
          is_admin: false,
          is_service_account: false,
        },
        {
          id: "2",
          email: "grace@example.com",
          role: "admin",
          is_admin: true,
          is_service_account: false,
        },
      ],
    });
    await rowAction(user, "grace@", "Remove from organisation");
    const dialog = await screen.findByRole("alertdialog", {
      name: "grace is the only admin",
    });
    expect(
      within(dialog).getByText(
        "Make someone else an admin first, so Example Org keeps one.",
      ),
    ).toBeVisible();
    expect(seen).toEqual([]);
  });

  it("never offers to remove yourself", async () => {
    const { user } = setup();
    const target = await row("ada@");
    await user.click(
      within(target).getByRole("button", { name: /Actions for/ }),
    );
    await screen.findByRole("menuitem", { name: "Change role" });
    expect(
      screen.queryByRole("menuitem", { name: "Remove from organisation" }),
    ).toBeNull();
  });

  it("withdraws an invitation", async () => {
    const { user, seen } = setup();
    await rowAction(user, "wilson@", "Remove from organisation");
    const dialog = await screen.findByRole("alertdialog", {
      name: "Withdraw the invitation to wilson@example.com?",
    });
    passGuard();
    await user.click(
      within(dialog).getByRole("button", { name: "Withdraw invitation" }),
    );
    expect(
      await screen.findByText("Invitation to wilson@example.com withdrawn"),
    ).toBeVisible();
    expect(seen).toContain("DELETE /api/v1/unstract/org-1/invitation/inv-new/");
  });
});

describe("Segments", () => {
  it("switches to Groups with a clean URL", async () => {
    const { user } = setup({ route: "/?q=kev" });
    await user.click(await screen.findByRole("radio", { name: "Groups 2" }));
    expect(await table("Groups")).toBeVisible();
    expect(location()).toBe("?view=groups");
  });

  it("offers Permissions only with a slot, and hands it the switch to place", async () => {
    const { user } = setup({
      permissions: (segments) => (
        <section data-testid="permissions-slot">
          <h2>Who can do what</h2>
          {segments}
        </section>
      ),
    });
    await user.click(await screen.findByRole("radio", { name: "Permissions" }));
    expect(location()).toBe("?view=permissions");
    const slot = await screen.findByTestId("permissions-slot");
    // The switch sits inside the slot, below its headline.
    expect(
      within(slot).getByRole("radio", { name: "Permissions" }),
    ).toBeChecked();
    expect(screen.queryByRole("table", { name: "Members" })).toBeNull();
    await user.click(within(slot).getByRole("radio", { name: /^Members/ }));
    expect(await table()).toBeVisible();
    expect(location()).toBe("");
  });

  it("falls back to Members for ?view=permissions without a slot", async () => {
    setup({ route: "/?view=permissions" });
    expect(await table()).toBeVisible();
    expect(screen.queryByRole("radio", { name: "Permissions" })).toBeNull();
  });
});
