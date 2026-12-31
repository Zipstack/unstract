import { screen, waitFor, within } from "@testing-library/react";
import type { RawAccess } from "@v1/services/sharing";
import { shareAdapters, sharingKeys } from "@v1/services/sharing";
import {
  apiPath,
  DEFAULT_SESSION,
  delay,
  expectNoA11yViolations,
  HttpResponse,
  http,
  mockApi,
  renderV1,
} from "@v1/test";
import {
  accessFixture,
  directoryHandlers,
  soleOwnerFixture,
} from "@v1/test/fixtures/sharing";
import { type JSX, useState } from "react";
import { expect, it, vi } from "vitest";
import {
  ShareAccessDialog,
  type ShareAccessDialogProps,
} from "./ShareAccessDialog";

const path = (p: `/${string}`) => apiPath(DEFAULT_SESSION, p);

// A modal hides the page behind it and adds focus guards, which axe flags.
const MODAL_SCAN = { rules: { "aria-hidden-focus": { enabled: false } } };

type Call = Readonly<{ method: string; path: string; body: unknown }>;

/** Answers one resource's endpoints, recording every write in order. */
function resourceHandlers(
  base: `/${string}`,
  accessPath: `/${string}`,
  access: RawAccess | (() => RawAccess),
  calls: Call[],
) {
  const record = async (request: Request) => {
    const url = new URL(request.url);
    const text = await request.text();
    calls.push({
      method: request.method,
      path: url.pathname,
      body: text ? JSON.parse(text) : null,
    });
  };
  return [
    ...directoryHandlers(DEFAULT_SESSION),
    http.get(path(accessPath), () =>
      HttpResponse.json(typeof access === "function" ? access() : access),
    ),
    http.post(path(`${base}share/`), async ({ request }) => {
      await record(request);
      return new HttpResponse(null, { status: 200 });
    }),
    http.post(path(`${base}owners/`), async ({ request }) => {
      await record(request);
      return HttpResponse.json({ id: "r-1", co_owners: [] });
    }),
    http.delete(path(`${base}owners/:userId/`), async ({ request }) => {
      await record(request);
      return new HttpResponse(null, { status: 204 });
    }),
  ];
}

const adapterHandlers = (calls: Call[], access: RawAccess = accessFixture) =>
  resourceHandlers("/adapter/r-1/", "/adapter/users/r-1/", access, calls);

function Harness(
  props: Partial<ShareAccessDialogProps> & { onClosed?: () => void },
): JSX.Element {
  const [open, setOpen] = useState(true);
  const { onClosed, ...rest } = props;
  return (
    <ShareAccessDialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) {
          onClosed?.();
        }
      }}
      adapter={shareAdapters.adapter}
      resourceId="r-1"
      resourceName="Sonnet 5 bedrock"
      description="Co-owners can edit this profile and use it in their own workflows"
      orgShareDescription="Everyone can use the profile in a workflow · only co-owners can edit it"
      canEdit
      {...rest}
    />
  );
}

async function openDialog() {
  const dialog = await screen.findByRole("dialog", {
    name: "Share “Sonnet 5 bedrock”",
  });
  await within(dialog).findByText("SHARED WITH", { exact: false });
  return dialog;
}

/** An element's text as read out: avatar initials are hidden. */
function visibleText(element: HTMLElement): string | null {
  const copy = element.cloneNode(true) as HTMLElement;
  for (const hidden of copy.querySelectorAll("[aria-hidden='true']")) {
    hidden.remove();
  }
  return copy.textContent;
}

const rowNames = (dialog: HTMLElement) =>
  within(within(dialog).getByRole("list"))
    .getAllByRole("listitem")
    .map(visibleText);

it("shows a skeleton, then who has access, and passes the accessibility scan", async () => {
  mockApi(
    ...directoryHandlers(DEFAULT_SESSION),
    http.get(path("/adapter/users/r-1/"), async () => {
      await delay(20);
      return HttpResponse.json(accessFixture);
    }),
  );
  renderV1(<Harness />);
  expect(await screen.findByText("Loading access")).toBeInTheDocument();
  const dialog = await openDialog();
  expect(
    within(dialog).getByText(
      "Co-owners can edit this profile and use it in their own workflows",
    ),
  ).toBeInTheDocument();
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).not.toBeChecked();
  expect(rowNames(dialog)).toEqual([
    "ada (you)ada@example.comOwner",
    "gracegrace@example.comCo-owner",
    "linuslinus@example.comCan use",
    "Platform team24 membersCan use",
  ]);
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeDisabled();
  await expectNoA11yViolations(document.body, MODAL_SCAN);
});

it("shares with a group picked by name", async () => {
  const calls: Call[] = [];
  mockApi(...adapterHandlers(calls));
  const onApplied = vi.fn();
  const onClosed = vi.fn();
  const { user } = renderV1(
    <Harness onApplied={onApplied} onClosed={onClosed} />,
  );
  const dialog = await openDialog();

  const picker = within(dialog).getByRole("combobox", {
    name: "Add people or groups",
  });
  await user.click(picker);
  await user.type(picker, "fin");
  await user.click(await screen.findByRole("option", { name: /Finance/ }));
  // Platform team is shared already, so it is not offered again.
  await user.clear(picker);
  await user.type(picker, "platform");
  expect(screen.queryByRole("option", { name: /Platform team/ })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(within(dialog).getByRole("button", { name: "Add" }));

  expect(rowNames(dialog)).toContain("Finance1 memberCan use");
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));

  await waitFor(() => expect(onClosed).toHaveBeenCalled());
  expect(onApplied).toHaveBeenCalledTimes(1);
  expect(calls).toEqual([
    {
      method: "POST",
      path: path("/adapter/r-1/share/"),
      body: { shared_groups: [11, 12] },
    },
  ]);
});

it("offers people by e-mail, admins included, never yourself, a service account or anyone listed", async () => {
  mockApi(...adapterHandlers([]));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("combobox", { name: "Add people or groups" }),
  );
  const options = (await screen.findAllByRole("option")).map(visibleText);
  expect(options).toEqual([
    "rootroot@example.com",
    "margaretmargaret@example.com",
    "Finance1 member",
  ]);
});

it("applies picked chips that were not added yet", async () => {
  const calls: Call[] = [];
  mockApi(...adapterHandlers(calls));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  const picker = within(dialog).getByRole("combobox", {
    name: "Add people or groups",
  });
  await user.click(picker);
  await user.type(picker, "margaret@");
  await user.click(await screen.findByRole("option", { name: /margaret/ }));
  await user.keyboard("{Escape}");
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]?.body).toEqual({ shared_users: [3, 6] });
});

it("shares a workflow with the whole organisation, listing only its owners", async () => {
  const calls: Call[] = [];
  mockApi(
    ...resourceHandlers(
      "/workflow/w-9/",
      "/workflow/w-9/users/",
      accessFixture,
      calls,
    ),
  );
  const { user } = renderV1(
    <Harness
      adapter={shareAdapters.workflow}
      resourceId="w-9"
      resourceName="Sonnet 5 bedrock"
    />,
  );
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  );
  expect(rowNames(dialog)).toEqual([
    "ada (you)ada@example.comOwner",
    "gracegrace@example.comCo-owner",
  ]);
  expect(
    within(dialog).queryByRole("combobox", { name: "Add people or groups" }),
  ).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(calls).toHaveLength(1));
  // The people and the group are kept for when the switch goes off again.
  expect(calls[0]).toEqual({
    method: "POST",
    path: path("/workflow/w-9/share/"),
    body: { shared_to_org: true },
  });
});

it("shows the last owner without a remove control, and says why", async () => {
  mockApi(...adapterHandlers([], soleOwnerFixture));
  renderV1(<Harness />);
  const dialog = await openDialog();
  expect(rowNames(dialog)).toEqual(["ada (you)ada@example.comOwner"]);
  expect(
    within(dialog).queryByRole("button", {
      name: "Access for ada@example.com",
    }),
  ).toBeNull();
  expect(
    within(dialog).getByText(/You are the only owner/),
  ).toBeInTheDocument();
});

it("guards the remaining owner once the other is removed", async () => {
  mockApi(...adapterHandlers([]));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  expect(within(dialog).queryByText(/the only owner/)).toBeNull();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for grace@example.com",
    }),
  );
  // No demotion: the backend has no atomic owner-to-viewer change.
  expect(
    screen.getAllByRole("menuitem").map((item) => item.textContent),
  ).toEqual(["Remove access"]);
  await user.click(screen.getByRole("menuitem", { name: "Remove access" }));
  expect(
    within(dialog).queryByRole("button", {
      name: "Access for ada@example.com",
    }),
  ).toBeNull();
  expect(
    within(dialog).getByText(/You are the only owner/),
  ).toBeInTheDocument();
});

it("makes an admin co-owner of a resource with a single owner", async () => {
  const calls: Call[] = [];
  mockApi(...adapterHandlers(calls, soleOwnerFixture));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  const picker = within(dialog).getByRole("combobox", {
    name: "Add people or groups",
  });
  await user.click(picker);
  await user.type(picker, "root");
  await user.click(await screen.findByRole("option", { name: /root/ }));
  await user.click(within(dialog).getByRole("button", { name: "Add" }));
  await user.click(
    within(dialog).getByRole("button", { name: "Access for root@example.com" }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));
  expect(rowNames(dialog)).toContain("rootroot@example.comCo-owner");
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(calls.length).toBeGreaterThan(0));
  expect(calls[0]).toEqual({
    method: "POST",
    path: path("/adapter/r-1/owners/"),
    body: { user_id: 4 },
  });
});

it("keeps the last-owner guard when an admin only gets Can use", async () => {
  mockApi(...adapterHandlers([], soleOwnerFixture));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  const picker = within(dialog).getByRole("combobox", {
    name: "Add people or groups",
  });
  await user.click(picker);
  await user.type(picker, "root");
  await user.click(await screen.findByRole("option", { name: /root/ }));
  await user.click(within(dialog).getByRole("button", { name: "Add" }));
  expect(rowNames(dialog)).toContain(
    "rootAdmins already have access. Make them a co-owner to give ownership.Can use",
  );
  expect(
    within(dialog).queryByRole("button", {
      name: "Access for ada@example.com",
    }),
  ).toBeNull();
  expect(
    within(dialog).getByText(/You are the only owner/),
  ).toBeInTheDocument();
  // Nothing to save: the admin's Can use row is never written.
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeDisabled();
});

it("leaves an admin at Can use out of the share, so no viewer row or e-mail", async () => {
  const calls: Call[] = [];
  mockApi(...adapterHandlers(calls));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  const picker = within(dialog).getByRole("combobox", {
    name: "Add people or groups",
  });
  await user.click(picker);
  await user.type(picker, "root");
  await user.click(await screen.findByRole("option", { name: /root/ }));
  await user.clear(picker);
  await user.type(picker, "margaret@");
  await user.click(await screen.findByRole("option", { name: /margaret/ }));
  await user.click(within(dialog).getByRole("button", { name: "Add" }));
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]).toEqual({
    method: "POST",
    path: path("/adapter/r-1/share/"),
    body: { shared_users: [3, 6] },
  });
});

it("never offers back an owner removed in this draft", async () => {
  mockApi(...adapterHandlers([]));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for grace@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Remove access" }));
  const picker = within(dialog).getByRole("combobox", {
    name: "Add people or groups",
  });
  await user.click(picker);
  await user.type(picker, "grace");
  expect(screen.queryByRole("option", { name: /grace/ })).toBeNull();
});

it("promotes a person to co-owner from the row menu", async () => {
  const calls: Call[] = [];
  mockApi(...adapterHandlers(calls));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));
  expect(rowNames(dialog)).toContain("linuslinus@example.comCo-owner");
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(calls).toHaveLength(2));
  expect(calls).toEqual([
    {
      method: "POST",
      path: path("/adapter/r-1/owners/"),
      body: { user_id: 3 },
    },
    {
      method: "POST",
      path: path("/adapter/r-1/share/"),
      body: { shared_users: [] },
    },
  ]);
});

it("removes a co-owner, a person and a group in one Apply", async () => {
  const calls: Call[] = [];
  mockApi(...adapterHandlers(calls));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  for (const name of [
    "Access for grace@example.com",
    "Access for linus@example.com",
    "Access for group Platform team",
  ]) {
    await user.click(within(dialog).getByRole("button", { name }));
    await user.click(screen.getByRole("menuitem", { name: "Remove access" }));
  }
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(calls).toHaveLength(2));
  expect(calls).toEqual([
    {
      method: "DELETE",
      path: path("/adapter/r-1/owners/2/"),
      body: null,
    },
    {
      method: "POST",
      path: path("/adapter/r-1/share/"),
      body: { shared_users: [], shared_groups: [] },
    },
  ]);
});

it("gives up your own ownership last, and does not read the list again", async () => {
  const calls: Call[] = [];
  let reads = 0;
  mockApi(
    http.get(path("/adapter/users/r-1/"), () => {
      reads += 1;
      return reads === 1
        ? HttpResponse.json(accessFixture)
        : HttpResponse.json({ detail: "Not found." }, { status: 404 });
    }),
    ...adapterHandlers(calls),
  );
  const onClosed = vi.fn();
  const { user } = renderV1(<Harness onClosed={onClosed} />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Remove access" }));
  await user.click(
    within(dialog).getByRole("button", { name: "Access for ada@example.com" }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Remove access" }));
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(onClosed).toHaveBeenCalled());
  expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
    `POST ${path("/adapter/r-1/share/")}`,
    `DELETE ${path("/adapter/r-1/owners/1/")}`,
  ]);
  await delay(20);
  expect(reads).toBe(1);
});

it("stops at a failed step, says what was saved and shows the access as it is now", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  const calls: Call[] = [];
  let promoted = false;
  mockApi(
    http.post(path("/adapter/r-1/share/"), () =>
      HttpResponse.json(
        {
          type: "validation_error",
          errors: [
            { code: "invalid", detail: "Not allowed.", attr: "shared_users" },
          ],
        },
        { status: 400, headers: { "X-Request-ID": "req-7" } },
      ),
    ),
    ...resourceHandlers(
      "/adapter/r-1/",
      "/adapter/users/r-1/",
      () =>
        promoted
          ? {
              ...accessFixture,
              co_owners: [
                ...accessFixture.co_owners,
                { id: 3, email: "linus@example.com" },
              ],
            }
          : accessFixture,
      calls,
    ),
  );
  const onClosed = vi.fn();
  const onApplied = vi.fn();
  const { user } = renderV1(
    <Harness onClosed={onClosed} onApplied={onApplied} />,
  );
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));
  promoted = true;
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));

  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent("1 of 2 changes were saved");
  expect(alert).toHaveTextContent("req-7");
  expect(calls.map((c) => c.method)).toEqual(["POST"]);
  expect(onClosed).not.toHaveBeenCalled();
  // The saved step changed ownership, so the caller's list must refresh too.
  expect(onApplied).toHaveBeenCalledTimes(1);
  // Read again: Linus is a co-owner now, and the draft starts from that.
  await waitFor(() =>
    expect(rowNames(dialog)).toContain("linuslinus@example.comCo-owner"),
  );
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeDisabled();
  // The refetch after our own Apply is not someone else's change.
  expect(
    within(dialog).queryByText("Someone else changed this access"),
  ).not.toBeInTheDocument();
});

it("keeps the draft when the read after a partly saved Apply fails, until Retry reads it", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  const calls: Call[] = [];
  let reads = 0;
  let readFails = false;
  const promotedAccess: RawAccess = {
    ...accessFixture,
    co_owners: [
      ...accessFixture.co_owners,
      { id: 3, email: "linus@example.com" },
    ],
  };
  mockApi(
    http.get(path("/adapter/users/r-1/"), () => {
      reads += 1;
      if (readFails) {
        return HttpResponse.json({ detail: "Unavailable" }, { status: 503 });
      }
      return HttpResponse.json(reads > 1 ? promotedAccess : accessFixture);
    }),
    http.post(path("/adapter/r-1/share/"), () =>
      HttpResponse.json({ detail: "Forbidden" }, { status: 403 }),
    ),
    ...adapterHandlers(calls),
  );
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));
  await user.click(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  );
  readFails = true;
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));

  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent("1 of 2 changes were saved");
  expect(alert).toHaveTextContent(
    "The access list could not be read again, so it may be out of date.",
  );
  expect(alert).not.toHaveTextContent("The list shows the access as it is now");
  // The draft is kept: the list it would reset to predates the Apply.
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).toBeChecked();

  readFails = false;
  await user.click(within(alert).getByRole("button", { name: "Retry" }));
  await waitFor(() =>
    expect(rowNames(dialog)).toContain("linuslinus@example.comCo-owner"),
  );
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).not.toBeChecked();
  expect(within(dialog).getByRole("alert")).toHaveTextContent(
    "The list shows the access as it is now.",
  );
});

/**
 * Promotes Linus and shares org-wide; the share call is refused, so each
 * Apply saves 1 of 2. `read` answers the access list after the first read.
 */
async function stagePartlySavedApply(read: () => Promise<Response>) {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  let reads = 0;
  mockApi(
    http.get(path("/adapter/users/r-1/"), () => {
      reads += 1;
      return reads > 1 ? read() : HttpResponse.json(accessFixture);
    }),
    http.post(path("/adapter/r-1/share/"), () =>
      HttpResponse.json({ detail: "Forbidden" }, { status: 403 }),
    ),
    ...adapterHandlers([]),
  );
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));
  await user.click(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  );
  return { user, dialog };
}

const promotedAccess: RawAccess = {
  ...accessFixture,
  co_owners: [
    ...accessFixture.co_owners,
    { id: 3, email: "linus@example.com" },
  ],
};
const unavailable = () =>
  HttpResponse.json({ detail: "Unavailable" }, { status: 503 });

it("locks the form while Retry reads the list again", async () => {
  let mode: "fail" | "slow" = "fail";
  let release: (() => void) | undefined;
  const { user, dialog } = await stagePartlySavedApply(async () => {
    if (mode === "fail") {
      return unavailable();
    }
    await new Promise<void>((resolve) => {
      release = resolve;
    });
    return HttpResponse.json(promotedAccess);
  });
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  const alert = await within(dialog).findByRole("alert");
  await within(alert).findByText(/could not be read again/);

  mode = "slow";
  await user.click(within(alert).getByRole("button", { name: "Retry" }));
  const toggle = within(dialog).getByRole("switch", {
    name: "Share with everyone in Example Org",
  });
  await waitFor(() => expect(toggle).toBeDisabled());
  expect(
    within(alert).queryByRole("button", { name: "Retry" }),
  ).not.toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeDisabled();

  await waitFor(() => expect(release).toBeDefined());
  release?.();
  await waitFor(() =>
    expect(rowNames(dialog)).toContain("linuslinus@example.comCo-owner"),
  );
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).toBeEnabled();
});

it("allows no further Apply until the list is read again", async () => {
  let readFails = true;
  const { user, dialog } = await stagePartlySavedApply(async () =>
    readFails ? unavailable() : HttpResponse.json(promotedAccess),
  );
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  const alert = await within(dialog).findByRole("alert");
  await within(alert).findByText(/could not be read again/);
  // The saved promotion would be sent again and refused.
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeDisabled();
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).toBeDisabled();

  readFails = false;
  await user.click(within(alert).getByRole("button", { name: "Retry" }));
  await waitFor(() =>
    expect(rowNames(dialog)).toContain("linuslinus@example.comCo-owner"),
  );
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).toBeEnabled();
  expect(within(dialog).getByRole("alert")).not.toHaveTextContent(
    "could not be read again",
  );
});

it("starts a fresh draft when the dialog moves to another resource", async () => {
  const calls: Call[] = [];
  mockApi(
    ...adapterHandlers(calls),
    ...resourceHandlers(
      "/adapter/r-2/",
      "/adapter/users/r-2/",
      accessFixture,
      calls,
    ),
  );
  const switchName = { name: "Share with everyone in Example Org" };
  // r-2's list is read first, so it is cached when the dialog returns to it.
  const { user, rerender } = renderV1(<Harness resourceId="r-2" />);
  await openDialog();
  rerender(<Harness resourceId="r-1" />);
  let dialog = await openDialog();
  await user.click(within(dialog).getByRole("switch", switchName));
  expect(within(dialog).getByRole("switch", switchName)).toBeChecked();

  rerender(<Harness resourceId="r-2" />);
  dialog = await openDialog();
  expect(within(dialog).getByRole("switch", switchName)).not.toBeChecked();
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeDisabled();
  expect(calls).toEqual([]);
});

it("locks a resource the dialog moves back to when its fresh read fails", async () => {
  const second = { fail: false };
  mockApi(
    ...adapterHandlers([]),
    http.get(path("/adapter/users/r-2/"), () =>
      second.fail
        ? HttpResponse.json({ detail: "Server error" }, { status: 500 })
        : HttpResponse.json(accessFixture),
    ),
  );
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  // r-2's list is read after the dialog opened, and stays cached.
  const { rerender } = renderV1(<Harness resourceId="r-2" />);
  await openDialog();
  rerender(<Harness resourceId="r-1" />);
  await openDialog();
  // The move back must come later than r-2's cached read.
  await new Promise((resolve) => setTimeout(resolve, 5));
  second.fail = true;
  rerender(<Harness resourceId="r-2" />);
  const dialog = await openDialog();
  expect(
    await within(dialog).findByText("Could not read who has access"),
  ).toBeInTheDocument();
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).toBeDisabled();
});

it("keeps the next resource's edits when an earlier resource's Retry ends", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  let r1Reads = 0;
  let release: (() => void) | undefined;
  mockApi(
    http.get(path("/adapter/users/r-1/"), async () => {
      r1Reads += 1;
      if (r1Reads === 2) {
        return unavailable();
      }
      if (r1Reads === 3) {
        await new Promise<void>((resolve) => {
          release = resolve;
        });
        return HttpResponse.json(promotedAccess);
      }
      return HttpResponse.json(accessFixture);
    }),
    http.post(path("/adapter/r-1/share/"), () =>
      HttpResponse.json({ detail: "Forbidden" }, { status: 403 }),
    ),
    ...adapterHandlers([]),
    ...resourceHandlers(
      "/adapter/r-2/",
      "/adapter/users/r-2/",
      accessFixture,
      [],
    ),
  );
  const switchName = { name: "Share with everyone in Example Org" };
  const { user, rerender, queryClient } = renderV1(
    <Harness resourceId="r-2" />,
  );
  await openDialog();
  rerender(<Harness resourceId="r-1" />);
  let dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));
  await user.click(within(dialog).getByRole("switch", switchName));
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  const alert = await within(dialog).findByRole("alert");
  await within(alert).findByText(/could not be read again/);
  await user.click(within(alert).getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(release).toBeDefined());

  rerender(<Harness resourceId="r-2" />);
  dialog = await openDialog();
  const r2Switch = within(dialog).getByRole("switch", switchName);
  await waitFor(() => expect(r2Switch).toBeEnabled());
  await user.click(r2Switch);
  expect(within(dialog).getByRole("switch", switchName)).toBeChecked();

  release?.();
  await waitFor(() =>
    expect(
      queryClient.getQueryState(sharingKeys.access("adapter", "r-1"))
        ?.fetchStatus,
    ).toBe("idle"),
  );
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(within(dialog).getByRole("switch", switchName)).toBeChecked();
});

it("says nothing was saved when the first step fails", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  mockApi(
    http.post(path("/adapter/r-1/share/"), () =>
      HttpResponse.json({ detail: "Forbidden" }, { status: 403 }),
    ),
    ...adapterHandlers([]),
  );
  const onApplied = vi.fn();
  const { user } = renderV1(<Harness onApplied={onApplied} />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  );
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "No changes were saved; your changes are still here to try again.",
  );
  expect(onApplied).not.toHaveBeenCalled();
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).toBeChecked();
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeEnabled();
});

it("throws staged changes away on Cancel", async () => {
  const calls: Call[] = [];
  mockApi(...adapterHandlers(calls));
  const onClosed = vi.fn();
  const { user } = renderV1(<Harness onClosed={onClosed} />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  );
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(onClosed).toHaveBeenCalled();
  expect(calls).toEqual([]);
});

it("is read-only for someone who may not change access", async () => {
  mockApi(...adapterHandlers([]));
  renderV1(<Harness canEdit={false} />);
  const dialog = await openDialog();
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).toBeDisabled();
  expect(within(dialog).queryByRole("combobox")).toBeNull();
  expect(
    within(dialog).queryByRole("button", { name: /^Access for/ }),
  ).toBeNull();
  expect(within(dialog).queryByText(/the only owner/)).toBeNull();
  expect(within(dialog).queryByRole("button", { name: "Apply" })).toBeNull();
  expect(
    within(dialog).getAllByRole("button", { name: "Close" }).length,
  ).toBeGreaterThan(0);
});

it("leaves out the organisation switch for a resource that cannot be shared org-wide", async () => {
  mockApi(...adapterHandlers([]));
  renderV1(<Harness allowOrgShare={false} />);
  const dialog = await openDialog();
  expect(within(dialog).queryByRole("switch")).toBeNull();
});

it("shows a failed read with Retry, which reads again", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  let fail = true;
  mockApi(
    ...directoryHandlers(DEFAULT_SESSION),
    http.get(path("/adapter/users/r-1/"), () =>
      fail
        ? HttpResponse.json({ detail: "Not found." }, { status: 404 })
        : HttpResponse.json(accessFixture),
    ),
  );
  const { user } = renderV1(<Harness />);
  const dialog = await screen.findByRole("dialog");
  const alert = await within(dialog).findByRole("alert");
  fail = false;
  await user.click(within(alert).getByRole("button", { name: "Retry" }));
  await openDialog();
});

it("drops chips left in the picker once the switch hides it", async () => {
  const calls: Call[] = [];
  mockApi(...adapterHandlers(calls));
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  const picker = within(dialog).getByRole("combobox", {
    name: "Add people or groups",
  });
  await user.click(picker);
  await user.type(picker, "margaret@");
  await user.click(await screen.findByRole("option", { name: /margaret/ }));
  await user.keyboard("{Escape}");
  await user.click(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  );
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]?.body).toEqual({ shared_to_org: true });
});

it("reads nothing while closed", async () => {
  renderV1(<Harness open={false} />);
  await delay(10);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("locks every control while Apply runs", async () => {
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  mockApi(
    http.post(path("/adapter/r-1/owners/"), async () => {
      await gate;
      return HttpResponse.json({ id: "r-1", co_owners: [] });
    }),
    ...adapterHandlers([]),
  );
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));

  await waitFor(() =>
    expect(
      within(dialog).getByRole("switch", {
        name: "Share with everyone in Example Org",
      }),
    ).toBeDisabled(),
  );
  expect(
    within(dialog).getByRole("combobox", { name: "Add people or groups" }),
  ).toBeDisabled();
  expect(within(dialog).getByRole("button", { name: "Add" })).toBeDisabled();
  for (const name of [
    "Access for linus@example.com",
    "Access for group Platform team",
  ]) {
    expect(within(dialog).getByRole("button", { name })).toBeDisabled();
  }
  release();
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
  );
});

/** Linus's access, with Margaret added by someone else once `changed` is set. */
function changingAccess() {
  const state = { changed: false };
  const read = (): RawAccess =>
    state.changed
      ? {
          ...accessFixture,
          shared_users: [
            ...accessFixture.shared_users,
            { id: 6, email: "margaret@example.com" },
          ],
        }
      : accessFixture;
  return { state, read };
}

it("keeps unsaved changes when someone else changes the access, until Start over", async () => {
  const { state, read } = changingAccess();
  mockApi(
    ...resourceHandlers("/adapter/r-1/", "/adapter/users/r-1/", read, []),
  );
  const { user, queryClient } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));

  state.changed = true;
  await queryClient.invalidateQueries();
  expect(
    await within(dialog).findByText("Someone else changed this access"),
  ).toBeInTheDocument();
  expect(rowNames(dialog)).toContain("linuslinus@example.comCo-owner");
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeEnabled();

  await user.click(within(dialog).getByRole("button", { name: "Start over" }));
  expect(
    within(dialog).queryByText("Someone else changed this access"),
  ).not.toBeInTheDocument();
  expect(rowNames(dialog)).toContain("linuslinus@example.comCan use");
  expect(rowNames(dialog)).toContain("margaretmargaret@example.comCan use");
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeDisabled();
});

it("shows a changed access list at once when nothing is unsaved", async () => {
  const { state, read } = changingAccess();
  mockApi(
    ...resourceHandlers("/adapter/r-1/", "/adapter/users/r-1/", read, []),
  );
  const { queryClient } = renderV1(<Harness />);
  const dialog = await openDialog();
  state.changed = true;
  await queryClient.invalidateQueries();
  await waitFor(() =>
    expect(rowNames(dialog)).toContain("margaretmargaret@example.comCan use"),
  );
  expect(
    within(dialog).queryByText("Someone else changed this access"),
  ).not.toBeInTheDocument();
});

it("shows a changed access list at once when only an admin was added at Can use", async () => {
  const { state, read } = changingAccess();
  mockApi(
    ...resourceHandlers("/adapter/r-1/", "/adapter/users/r-1/", read, []),
  );
  const { user, queryClient } = renderV1(<Harness />);
  const dialog = await openDialog();
  const picker = within(dialog).getByRole("combobox", {
    name: "Add people or groups",
  });
  await user.click(picker);
  await user.type(picker, "root");
  await user.click(await screen.findByRole("option", { name: /root/ }));
  await user.click(within(dialog).getByRole("button", { name: "Add" }));

  state.changed = true;
  await queryClient.invalidateQueries();
  await waitFor(() =>
    expect(rowNames(dialog)).toContain("margaretmargaret@example.comCan use"),
  );
  expect(
    within(dialog).queryByText("Someone else changed this access"),
  ).not.toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Apply" })).toBeDisabled();
});

it("clears a refused Apply's error on Start over", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  const { state, read } = changingAccess();
  mockApi(
    http.post(path("/adapter/r-1/share/"), () => {
      state.changed = true;
      return HttpResponse.json({ detail: "Forbidden" }, { status: 403 });
    }),
    ...resourceHandlers("/adapter/r-1/", "/adapter/users/r-1/", read, []),
  );
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  );
  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "No changes were saved",
  );
  await user.click(
    await within(dialog).findByRole("button", { name: "Start over" }),
  );
  expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  expect(
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    }),
  ).not.toBeChecked();
});

it("offers no Start over while Apply runs", async () => {
  const { state, read } = changingAccess();
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  mockApi(
    http.post(path("/adapter/r-1/owners/"), async () => {
      await gate;
      return HttpResponse.json({ id: "r-1", co_owners: [] });
    }),
    ...resourceHandlers("/adapter/r-1/", "/adapter/users/r-1/", read, []),
  );
  const { user, queryClient } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for linus@example.com",
    }),
  );
  await user.click(screen.getByRole("menuitem", { name: "Make co-owner" }));
  state.changed = true;
  await queryClient.invalidateQueries();
  expect(
    await within(dialog).findByRole("button", { name: "Start over" }),
  ).toBeInTheDocument();

  await user.click(within(dialog).getByRole("button", { name: "Apply" }));
  await waitFor(() =>
    expect(
      within(dialog).queryByRole("button", { name: "Start over" }),
    ).not.toBeInTheDocument(),
  );
  expect(
    within(dialog).getByText("Someone else changed this access"),
  ).toBeInTheDocument();
  release();
  await waitFor(() =>
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
  );
});

it("waits for the fresh read before a reopened dialog can be edited", async () => {
  const gate: { hold: boolean; release: () => void } = {
    hold: false,
    release: () => undefined,
  };
  mockApi(
    ...directoryHandlers(DEFAULT_SESSION),
    http.get(path("/adapter/users/r-1/"), async () => {
      if (gate.hold) {
        await new Promise<void>((resolve) => {
          gate.release = resolve;
        });
      }
      return HttpResponse.json(accessFixture);
    }),
  );
  function Reopen(): JSX.Element {
    const [open, setOpen] = useState(true);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          Open share
        </button>
        <ShareAccessDialog
          open={open}
          onOpenChange={setOpen}
          adapter={shareAdapters.adapter}
          resourceId="r-1"
          resourceName="Sonnet 5 bedrock"
          canEdit
        />
      </>
    );
  }
  const { user } = renderV1(<Reopen />);
  let dialog = await openDialog();
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

  gate.hold = true;
  await user.click(screen.getByRole("button", { name: "Open share" }));
  dialog = await openDialog();
  const toggle = () =>
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    });
  // The cached list shows, locked, until the read lands.
  await waitFor(() => expect(toggle()).toBeDisabled());
  gate.release();
  await waitFor(() => expect(toggle()).toBeEnabled());
});

it("offers only Remove access on a person no longer in the organisation", async () => {
  mockApi(
    ...adapterHandlers([], {
      ...accessFixture,
      shared_users: [
        ...accessFixture.shared_users,
        { id: 9, email: "gone@example.com" },
      ],
    }),
  );
  const { user } = renderV1(<Harness />);
  const dialog = await openDialog();
  await user.click(
    within(dialog).getByRole("button", {
      name: "Access for gone@example.com",
    }),
  );
  const items = screen.getAllByRole("menuitem").map((item) => item.textContent);
  expect(items).toEqual(["Remove access"]);
});

it("keeps a reopened dialog locked when its fresh read fails, until Retry reads it", async () => {
  const read = { fail: false };
  mockApi(
    ...directoryHandlers(DEFAULT_SESSION),
    http.get(path("/adapter/users/r-1/"), () =>
      read.fail
        ? HttpResponse.json({ detail: "Server error" }, { status: 500 })
        : HttpResponse.json(accessFixture),
    ),
  );
  function Reopen(): JSX.Element {
    const [open, setOpen] = useState(true);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          Open share
        </button>
        <ShareAccessDialog
          open={open}
          onOpenChange={setOpen}
          adapter={shareAdapters.adapter}
          resourceId="r-1"
          resourceName="Sonnet 5 bedrock"
          canEdit
        />
      </>
    );
  }
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  const { user } = renderV1(<Reopen />);
  let dialog = await openDialog();
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

  read.fail = true;
  await user.click(screen.getByRole("button", { name: "Open share" }));
  dialog = await openDialog();
  const toggle = () =>
    within(dialog).getByRole("switch", {
      name: "Share with everyone in Example Org",
    });
  expect(
    await within(dialog).findByText("Could not read who has access"),
  ).toBeInTheDocument();
  expect(toggle()).toBeDisabled();

  read.fail = false;
  await user.click(within(dialog).getByRole("button", { name: /retry/i }));
  await waitFor(() => expect(toggle()).toBeEnabled());
  expect(
    within(dialog).queryByText("Could not read who has access"),
  ).not.toBeInTheDocument();
});
