import { screen, waitFor, within } from "@testing-library/react";
import { ConfirmHost } from "@v1/components/ui/dialog";
import { ANSWER_GUARD_MS } from "@v1/components/ui/dialog/ConfirmHost";
import { Toaster } from "@v1/components/ui/feedback";
import { AccessTab } from "@v1/pages/platform/access/AccessTab";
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
  accessGroups,
  accessHandlers,
} from "@v1/test/fixtures/access";
import { useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@v1/pages/platform/access/distribution", () => ({
  accessDistribution: () => "cloud",
}));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], shouldAdvanceTime: true });
});
afterEach(() => {
  vi.useRealTimers();
});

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
  options: AccessFixture & { route?: string } = {},
  session = DEFAULT_SESSION,
) {
  const seen: string[] = [];
  const reads: string[] = [];
  mockApi(...accessHandlers(session, { ...options, seen, reads }));
  const view = renderV1(
    <>
      <AccessTab />
      <Location />
      <ConfirmHost />
      <Toaster />
    </>,
    { session, route: options.route ?? "/?view=groups" },
  );
  return { ...view, seen, reads };
}

const row = (text: string) =>
  waitFor(() => {
    const found = within(screen.getByRole("table", { name: "Groups" }))
      .getAllByRole("row")
      .find((r) => r.textContent?.includes(text));
    if (!found) {
      throw new Error(`No row with ${text}`);
    }
    return found;
  });
const OPS = {
  id: 13,
  name: "Ops",
  description: "",
  created_by: 1,
  member_count: 0,
  created_at: "2026-12-01T10:00:00Z",
  modified_at: "2026-12-01T10:00:00Z",
};

// drf-standardized-errors, as the group serializers' `{code, detail}` arrives.
const limitError = (code: string) => ({
  type: "validation_error",
  errors: [
    { code: "invalid", detail: code, attr: "code" },
    { code: "invalid", detail: "Over the limit.", attr: "detail" },
  ],
});
const location = () => screen.getByTestId("location").textContent;

describe("Groups list", () => {
  it("lists groups with members, grants and who made them", async () => {
    const { container } = setup();
    const qa = await row("QA");
    expect(qa).toHaveTextContent("Testing team");
    expect(qa).toHaveTextContent("1 member");
    await waitFor(() =>
      expect(qa).toHaveTextContent("2 workflows · 1 API deployment"),
    );
    expect(qa).toHaveTextContent("4 Apr 2026");
    // The creator has left: no e-mail to show.
    const demo = await row("Demo (GTM)");
    await waitFor(() => expect(demo).toHaveTextContent("Nothing yet"));
    expect(screen.getByTestId("access-groups-banner")).toHaveTextContent(
      "3 of 4 members belong to no group",
    );
    expect(screen.getByRole("radio", { name: "Groups 2" })).toBeChecked();
    expect(screen.getByRole("columnheader", { name: "Grants" })).toBeVisible();
    await expect(container).toHaveNoA11yViolations();
  });

  it("Assign members opens Members narrowed to people in no group", async () => {
    const { user } = setup();
    await user.click(
      await screen.findByRole("button", { name: "Assign members" }),
    );
    expect(location()).toBe("?group=none");
    expect(await screen.findByRole("table", { name: "Members" })).toBeVisible();
  });

  it("searches group names and says when nothing matches", async () => {
    const { user } = setup({ route: "/?view=groups&q=zzz" });
    expect(await screen.findByText("No group matches “zzz”")).toBeVisible();
    await user.click(
      within(screen.getByTestId("access-groups")).getAllByRole("button", {
        name: "Clear search",
      })[0],
    );
    await row("QA");
  });

  it("invites a first group when there are none", async () => {
    setup({ groups: [] });
    expect(await screen.findByText("No groups yet")).toBeVisible();
  });

  it("shows a member groups without grants or changes", async () => {
    const { reads } = setup({}, MEMBER);
    await row("QA");
    // Grants are admin-only on the backend: they are not asked for.
    expect(reads.some((r) => r.endsWith("/resources/"))).toBe(false);
    expect(screen.queryByRole("columnheader", { name: "Grants" })).toBeNull();
    expect(screen.queryByRole("button", { name: "New group" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Assign members" })).toBeNull();
  });

  it("says when the groups could not be loaded", async () => {
    setup();
    mockApi(
      http.get(apiPath(DEFAULT_SESSION, "/groups/"), () =>
        HttpResponse.json({ detail: "down" }, { status: 500 }),
      ),
    );
    expect(await screen.findByText("Could not load the groups")).toBeVisible();
  });
});

describe("New group", () => {
  it("creates a group, adds the people picked, then opens it", async () => {
    const { user, seen } = setup();
    await user.click(await screen.findByRole("button", { name: "New group" }));
    const dialog = await screen.findByTestId("access-group-form");
    await user.type(
      within(dialog).getByRole("textbox", { name: "Name" }),
      "Ops",
    );
    await user.click(within(dialog).getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: /kevin/ }));
    expect(within(dialog).getByText("1 selected")).toBeVisible();
    // The new group is in the list the dialog reads back.
    mockApi(
      http.get(apiPath(DEFAULT_SESSION, "/groups/"), () =>
        HttpResponse.json([
          ...accessGroups(),
          {
            id: 13,
            name: "Ops",
            description: "",
            created_by: 1,
            member_count: 0,
            created_at: "2026-12-01T10:00:00Z",
            modified_at: "2026-12-01T10:00:00Z",
          },
        ]),
      ),
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Create group" }),
    );
    expect(await screen.findByText("Group Ops created")).toBeVisible();
    expect(seen).toEqual([
      `POST /api/v1/unstract/org-1/groups/ {"name":"Ops","description":""}`,
      `POST /api/v1/unstract/org-1/groups/13/members/ {"user_ids":[3]}`,
    ]);
    await waitFor(() => expect(location()).toContain("group=13"));
    expect(await screen.findByTestId("access-group-drawer")).toBeVisible();
  });

  it("creates a group with nobody in it in one call", async () => {
    const { user, seen } = setup();
    await user.click(await screen.findByRole("button", { name: "New group" }));
    const dialog = await screen.findByTestId("access-group-form");
    await user.type(
      within(dialog).getByRole("textbox", { name: "Name" }),
      "Ops",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Create group" }),
    );
    await screen.findByText("Group Ops created");
    expect(seen).toEqual([
      `POST /api/v1/unstract/org-1/groups/ {"name":"Ops","description":""}`,
    ]);
  });

  it("says so when the new group cannot be found to add its people", async () => {
    const { user, seen } = setup();
    await user.click(await screen.findByRole("button", { name: "New group" }));
    const dialog = await screen.findByTestId("access-group-form");
    await user.type(
      within(dialog).getByRole("textbox", { name: "Name" }),
      "Ops",
    );
    await user.click(within(dialog).getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: /kevin/ }));
    await user.click(
      within(dialog).getByRole("button", { name: "Create group" }),
    );
    expect(
      await screen.findByText("Group created; adding members failed"),
    ).toBeVisible();
    expect(
      screen.getAllByText(/renamed or removed before its members/)[0],
    ).toBeVisible();
    expect(screen.queryByText("Group Ops created")).toBeNull();
    expect(seen).toEqual([
      `POST /api/v1/unstract/org-1/groups/ {"name":"Ops","description":""}`,
    ]);
  });

  it("refuses an empty or taken name before sending", async () => {
    const { user, seen } = setup();
    await user.click(await screen.findByRole("button", { name: "New group" }));
    const dialog = await screen.findByTestId("access-group-form");
    await user.click(
      within(dialog).getByRole("button", { name: "Create group" }),
    );
    expect(within(dialog).getByText("Give the group a name.")).toBeVisible();
    await user.type(
      within(dialog).getByRole("textbox", { name: "Name" }),
      "QA",
    );
    expect(
      within(dialog).getByText("A group named “QA” already exists."),
    ).toBeVisible();
    expect(seen).toEqual([]);
  });

  it("says the group exists when adding its people fails, and opens it", async () => {
    const { user } = setup();
    let created = false;
    mockApi(
      http.post(apiPath(DEFAULT_SESSION, "/groups/"), () => {
        created = true;
        return HttpResponse.json({}, { status: 201 });
      }),
      http.get(apiPath(DEFAULT_SESSION, "/groups/"), () =>
        HttpResponse.json([...accessGroups(), ...(created ? [OPS] : [])]),
      ),
      http.post(apiPath(DEFAULT_SESSION, "/groups/:id/members/"), () =>
        HttpResponse.json(limitError("MAX_MEMBERS_PER_GROUP_EXCEEDED"), {
          status: 400,
        }),
      ),
    );
    await user.click(await screen.findByRole("button", { name: "New group" }));
    const dialog = await screen.findByTestId("access-group-form");
    await user.type(
      within(dialog).getByRole("textbox", { name: "Name" }),
      "Ops",
    );
    await user.click(within(dialog).getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: /kevin/ }));
    await user.click(
      within(dialog).getByRole("button", { name: "Create group" }),
    );
    expect(
      await screen.findByText("Group created; adding members failed"),
    ).toBeVisible();
    expect(
      screen.getByText(
        "That would put more people in the group than it may hold.",
      ),
    ).toBeVisible();
    await waitFor(() => expect(location()).toContain("group=13"));
  });

  it("shows the server's refusal inline", async () => {
    const { user } = setup();
    mockApi(
      http.post(apiPath(DEFAULT_SESSION, "/groups/"), () =>
        HttpResponse.json(limitError("MAX_GROUPS_PER_ORG_EXCEEDED"), {
          status: 400,
        }),
      ),
    );
    await user.click(await screen.findByRole("button", { name: "New group" }));
    const dialog = await screen.findByTestId("access-group-form");
    await user.type(
      within(dialog).getByRole("textbox", { name: "Name" }),
      "Ops",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Create group" }),
    );
    expect(
      await within(dialog).findByText(
        "The organisation has as many groups as it may. Delete one first.",
      ),
    ).toBeVisible();
  });
});

describe("Group detail", () => {
  it("shows members and what the group reaches", async () => {
    setup({ route: "/?view=groups&group=11" });
    const drawer = await screen.findByTestId("access-group-drawer");
    expect(drawer).toHaveTextContent(
      "Testing team · created 4 Apr 2026 by grace@example.com",
    );
    expect(await within(drawer).findByText("arun@example.com")).toBeVisible();
    expect(
      within(drawer).getByText(
        "Everyone in QA can open and run these, whoever made them.",
      ),
    ).toBeVisible();
    expect(await within(drawer).findByText("2 workflows")).toBeVisible();
    expect(
      within(drawer).getByText("Invoice split · Claims intake"),
    ).toBeVisible();
  });

  it("opens from a row and closes back to the list", async () => {
    const { user } = setup();
    await user.click(await row("QA"));
    expect(await screen.findByTestId("access-group-drawer")).toBeVisible();
    expect(location()).toContain("group=11");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(location()).toBe("?view=groups"));
  });

  it("adds people who are not in it yet", async () => {
    const { user, seen } = setup({ route: "/?view=groups&group=11" });
    const drawer = await screen.findByTestId("access-group-drawer");
    await user.click(
      await within(drawer).findByRole("button", { name: "Add members" }),
    );
    await user.click(
      within(drawer).getByRole("combobox", { name: "People to add to QA" }),
    );
    expect(screen.queryByRole("option", { name: /arun/ })).toBeNull();
    await user.click(await screen.findByRole("option", { name: /kevin/ }));
    await user.click(within(drawer).getByRole("button", { name: "Add" }));
    expect(await screen.findByText("1 person added to QA")).toBeVisible();
    expect(seen).toEqual([
      `POST /api/v1/unstract/org-1/groups/11/members/ {"user_ids":[3]}`,
    ]);
  });

  it("removes a member after the confirm", async () => {
    const { user, seen } = setup({ route: "/?view=groups&group=11" });
    const drawer = await screen.findByTestId("access-group-drawer");
    await user.click(
      await within(drawer).findByRole("button", {
        name: "Remove arun@example.com from QA",
      }),
    );
    const dialog = await screen.findByRole("alertdialog", {
      name: "Remove arun from QA?",
    });
    passGuard();
    await user.click(within(dialog).getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("arun removed from QA")).toBeVisible();
    expect(seen).toEqual([
      "DELETE /api/v1/unstract/org-1/groups/11/members/4/",
    ]);
  });

  it("deletes the group, saying what its members lose", async () => {
    const { user, seen } = setup({ route: "/?view=groups&group=11" });
    const drawer = await screen.findByTestId("access-group-drawer");
    await user.click(
      within(drawer).getByRole("button", { name: "Delete group" }),
    );
    const dialog = await screen.findByRole("alertdialog", {
      name: "Delete group QA?",
    });
    expect(dialog).toHaveTextContent(
      "Deleting revokes access to 3 resources for 1 member",
    );
    passGuard();
    await user.click(
      within(dialog).getByRole("button", { name: "Delete group" }),
    );
    expect(await screen.findByText("Group QA deleted")).toBeVisible();
    expect(seen).toEqual(["DELETE /api/v1/unstract/org-1/groups/11/"]);
  });

  it("edits the name and description", async () => {
    const { user, seen } = setup({ route: "/?view=groups&group=11" });
    const drawer = await screen.findByTestId("access-group-drawer");
    await user.click(
      within(drawer).getByRole("button", { name: "Edit group" }),
    );
    const dialog = await screen.findByTestId("access-group-form");
    const name = within(dialog).getByRole("textbox", { name: "Name" });
    await user.clear(name);
    await user.type(name, "Quality");
    expect(within(dialog).queryByRole("combobox")).toBeNull();
    await user.click(
      within(dialog).getByRole("button", { name: "Save group" }),
    );
    expect(await screen.findByText("Group saved")).toBeVisible();
    expect(seen).toEqual([
      `PATCH /api/v1/unstract/org-1/groups/11/ {"name":"Quality","description":"Testing team"}`,
    ]);
  });

  it("shows a member the group without changes or grants", async () => {
    setup({ route: "/?view=groups&group=11" }, MEMBER);
    const drawer = await screen.findByTestId("access-group-drawer");
    expect(await within(drawer).findByText("arun@example.com")).toBeVisible();
    expect(
      within(drawer).queryByRole("button", { name: "Add members" }),
    ).toBeNull();
    expect(
      within(drawer).queryByRole("button", { name: "Delete group" }),
    ).toBeNull();
    expect(within(drawer).queryByText(/whoever made them/)).toBeNull();
    expect(
      within(drawer).queryByRole("button", { name: "Edit group" }),
    ).toBeNull();
    expect(
      within(drawer).queryByRole("button", {
        name: "Remove arun@example.com from QA",
      }),
    ).toBeNull();
  });
});

describe("Row actions", () => {
  it("edits and deletes from the list", async () => {
    const { user, seen } = setup();
    const demo = await row("Demo (GTM)");
    await user.click(within(demo).getByRole("button", { name: /Actions for/ }));
    await user.click(
      await screen.findByRole("menuitem", { name: "Delete group" }),
    );
    const dialog = await screen.findByRole("alertdialog", {
      name: "Delete group Demo (GTM)?",
    });
    expect(dialog).toHaveTextContent(
      "Members will lose access to anything shared with this group",
    );
    passGuard();
    await user.click(
      within(dialog).getByRole("button", { name: "Delete group" }),
    );
    await screen.findByText("Group Demo (GTM) deleted");
    expect(seen).toEqual(["DELETE /api/v1/unstract/org-1/groups/12/"]);
    await user.click(
      within(await row("QA")).getByRole("button", { name: /Actions for/ }),
    );
    await user.click(
      await screen.findByRole("menuitem", { name: "Edit group" }),
    );
    expect(await screen.findByTestId("access-group-form")).toHaveTextContent(
      "Edit group",
    );
  });
});
