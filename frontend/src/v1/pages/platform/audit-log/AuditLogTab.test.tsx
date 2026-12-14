import { screen, waitFor, within } from "@testing-library/react";
import { type NotifyInput, setNotifier } from "@v1/lib/notify";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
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
  type AuditRequests,
  auditEventFixtures,
  auditHandlers,
} from "@v1/test/fixtures/audit";
import { useNavigationType } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuditLogTab } from "./AuditLogTab";

/** How the router got to the current entry: PUSH, REPLACE or POP. */
function NavigationProbe() {
  return <output data-testid="navigation">{useNavigationType()}</output>;
}

const ROUTE = `/${DEFAULT_SESSION.organization.urlName}/settings/platform/audit-log`;
const PATH = "/:orgName/settings/platform/audit-log";
const EVENTS = apiPath(DEFAULT_SESSION, "/platform/audit/");
const EXPORT = apiPath(DEFAULT_SESSION, "/platform/audit/export/");

let seen: AuditRequests;

beforeEach(() => {
  seen = { events: [], exports: [] };
  // A 1440 screen, so every column shows (DataTable drops them by priority).
  vi.stubGlobal("matchMedia", (query: string) => {
    const min = /min-width: (\d+)px/.exec(query);
    return {
      media: query,
      matches: min !== null && Number(min[1]) <= 1440,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      onchange: null,
      dispatchEvent: () => true,
    };
  });
});

function render(search = "") {
  return renderV1(<AuditLogTab />, { route: `${ROUTE}${search}`, path: PATH });
}

function lastEvents(): URLSearchParams {
  const last = seen.events.at(-1);
  if (!last) {
    throw new Error("no events request");
  }
  return last;
}

let unsetNotifier: (() => void) | undefined;
afterEach(() => unsetNotifier?.());

function captureToasts(): NotifyInput[] {
  const shown: NotifyInput[] = [];
  unsetNotifier = setNotifier({
    show: (input) => {
      shown.push(input);
      return String(shown.length);
    },
    dismiss: () => undefined,
  });
  return shown;
}

describe("members", () => {
  it("see the no-permission state and nothing is fetched", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    renderV1(<AuditLogTab />, {
      route: ROUTE,
      path: PATH,
      session: makeSession({ role: "user" }),
    });
    expect(screen.getByTestId(STATE_TEST_IDS.noPermission)).toBeVisible();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(seen.events).toEqual([]);
  });

  it("see it too when the API refuses an admin (403)", async () => {
    mockApi(
      http.get(EVENTS, () =>
        HttpResponse.json(
          { type: "client_error", errors: [{ detail: "Forbidden" }] },
          { status: 403 },
        ),
      ),
      ...auditHandlers(DEFAULT_SESSION, seen),
    );
    render();
    expect(
      await screen.findByTestId(STATE_TEST_IDS.noPermission),
    ).toBeVisible();
  });
});

describe("the log", () => {
  it("shows the events, the count for the range and the retention note", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen, { retentionDays: 90 }));
    render();
    expect(await screen.findByText("kevin@zipstack.com")).toBeVisible();
    expect(screen.getByTestId("audit-count")).toHaveTextContent(
      "4 events in the last 30 days",
    );
    expect(screen.getByTestId("audit-retention")).toHaveTextContent(
      "Events are kept for 90 days, then deleted.",
    );
    const row = screen.getByTestId("audit-events-row-e1");
    expect(within(row).getByText("tanushree@zipstack.com")).toBeVisible();
    expect(within(row).getByText("Role changed")).toBeVisible();
    expect(
      within(row).getByText("unstract_user → unstract_admin"),
    ).toBeVisible();
    const keyRow = screen.getByTestId("audit-events-row-e2");
    expect(within(keyRow).getByText("ci-deploy")).toBeVisible();
    expect(within(keyRow).getByText("API key")).toBeVisible();
  });

  it("asks for the last 30 days by default, from local midnight", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 8, 30, 15, 0));
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    render();
    await screen.findByText("kevin@zipstack.com");
    expect(lastEvents().get("from")).toBe(new Date(2026, 8, 1).toISOString());
    expect(lastEvents().get("page_size")).toBe("25");
    vi.useRealTimers();
  });

  it("asks for the whole retention period when the range is cleared", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    render("?range=");
    await screen.findByText("kevin@zipstack.com");
    expect(lastEvents().has("from")).toBe(false);
    expect(screen.getByTestId("audit-count")).toHaveTextContent(/^4 events$/);
  });

  it("filters by action and person from the server's lists, in the URL", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    const { user } = render();
    await screen.findByText("kevin@zipstack.com");

    await user.click(screen.getByRole("button", { name: /^Action:/ }));
    await user.click(
      await screen.findByRole("menuitemcheckbox", { name: "Key rotated" }),
    );
    await waitFor(() =>
      expect(lastEvents().getAll("action")).toEqual(["key.rotated"]),
    );
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("button", { name: /^Who:/ }));
    await user.click(
      await screen.findByRole("menuitemradio", {
        name: "shuveb@zipstack.com",
      }),
    );
    await waitFor(() =>
      expect(lastEvents().get("actor")).toBe("shuveb@zipstack.com"),
    );
  });

  it("offers one person per e-mail", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    const { user } = render();
    await screen.findByText("kevin@zipstack.com");
    await user.click(screen.getByRole("button", { name: /^Who:/ }));
    expect(
      await screen.findAllByRole("menuitemradio", {
        name: "service-account@zipstack.com",
      }),
    ).toHaveLength(1);
  });

  it("searches people, keys or groups", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    const { user } = render();
    await screen.findByText("kevin@zipstack.com");
    await user.type(
      screen.getByPlaceholderText("Search people, keys or groups"),
      "kevin{Enter}",
    );
    await waitFor(() => expect(lastEvents().get("search")).toBe("kevin"));
  });

  it("expands a row to its full record, with the request id to copy", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    const { user } = render();
    await screen.findByText("kevin@zipstack.com");
    await user.click(screen.getByTestId("audit-events-expand-e1"));
    const detail = await screen.findByTestId("audit-event-detail");
    expect(
      within(detail).getByText(auditEventFixtures[0].request_id),
    ).toBeVisible();
    expect(
      within(detail).getByRole("button", { name: "Copy request id" }),
    ).toBeVisible();
    expect(within(detail).getByText("member.role_changed")).toBeVisible();
    expect(within(detail).getByText("Person")).toBeVisible();
  });

  it("names an API key's service account and a field the change removed", async () => {
    mockApi(
      ...auditHandlers(DEFAULT_SESSION, seen, {
        events: [auditEventFixtures[1], auditEventFixtures[2]],
      }),
    );
    const { user } = render();
    await screen.findByText("ci-deploy");
    await user.click(screen.getByTestId("audit-events-expand-e2"));
    const keyDetail = await screen.findByTestId("audit-event-detail");
    expect(
      within(keyDetail).getByText("ci-deploy (service-account@zipstack.com)"),
    ).toBeVisible();
    expect(
      within(keyDetail).getByText("No field changes recorded"),
    ).toBeVisible();
    await user.click(screen.getByTestId("audit-events-expand-e2"));
    await user.click(screen.getByTestId("audit-events-expand-e3"));
    const removedDetail = await screen.findByTestId("audit-event-detail");
    expect(within(removedDetail).getByText("(removed)")).toBeVisible();
    expect(within(removedDetail).getByText("unstract_user")).toBeVisible();
  });

  it("says when the range has no events", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen, { events: [] }));
    render();
    expect(await screen.findByText("No events in this range.")).toBeVisible();
  });

  it("offers Clear filters when the filters match nothing", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen, { events: [] }));
    const { user } = render("?q=nobody");
    await user.click(
      await screen.findByRole("button", { name: "Clear filters" }),
    );
    await waitFor(() => expect(lastEvents().has("search")).toBe(false));
  });

  it("shows a failed read inline with Retry", async () => {
    let fail = true;
    mockApi(
      http.get(EVENTS, () =>
        fail
          ? HttpResponse.json({ message: "down" }, { status: 500 })
          : undefined,
      ),
      ...auditHandlers(DEFAULT_SESSION, seen),
    );
    const { user } = render();
    expect(
      await screen.findByText("Could not load the audit log"),
    ).toBeVisible();
    fail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("kevin@zipstack.com")).toBeVisible();
  });

  it("goes back to page 1 when the page is past the end (404)", async () => {
    mockApi(
      http.get(EVENTS, ({ request }) =>
        new URL(request.url).searchParams.get("page") === "9"
          ? HttpResponse.json(
              {
                type: "client_error",
                errors: [{ code: "not_found", detail: "Invalid page." }],
              },
              { status: 404 },
            )
          : undefined,
      ),
      ...auditHandlers(DEFAULT_SESSION, seen),
    );
    renderV1(
      <>
        <AuditLogTab />
        <NavigationProbe />
      </>,
      { route: `${ROUTE}?page=9`, path: PATH },
    );
    expect(await screen.findByText("kevin@zipstack.com")).toBeVisible();
    expect(lastEvents().get("page")).toBe("1");
    // Replaced, not pushed: Back must not land on the page past the end.
    expect(screen.getByTestId("navigation")).toHaveTextContent("REPLACE");
    expect(screen.queryByText("Could not load the audit log")).toBeNull();
  });
});

describe("accessibility", () => {
  it.each([
    "light",
    "dark",
    "unstract",
  ] as const)("has no axe violations in %s, with a row open", async (theme) => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    const { user, container } = renderV1(<AuditLogTab />, {
      route: ROUTE,
      path: PATH,
      theme,
    });
    await screen.findByText("kevin@zipstack.com");
    await user.click(screen.getByTestId("audit-events-expand-e1"));
    await screen.findByTestId("audit-event-detail");
    await expect(container).toHaveNoA11yViolations();
  });
});

describe("Export CSV", () => {
  it("downloads the CSV for the filters on screen", async () => {
    mockApi(...auditHandlers(DEFAULT_SESSION, seen));
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:audit");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    const { user } = render("?action=key.rotated");
    await screen.findByText("kevin@zipstack.com");
    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    const link = click.mock.contexts[0] as HTMLAnchorElement;
    expect(link.download).toBe("platform_audit_20260915_114200.csv");
    expect(seen.exports[0].getAll("action")).toEqual(["key.rotated"]);
    expect(seen.exports[0].get("from")).toBe(lastEvents().get("from"));
  });

  it("asks to narrow the filters when too many events match (413)", async () => {
    const toasts = captureToasts();
    mockApi(
      http.get(EXPORT, () =>
        HttpResponse.json(
          {
            type: "client_error",
            errors: [{ code: "export_too_large", detail: "Too many." }],
          },
          { status: 413 },
        ),
      ),
      ...auditHandlers(DEFAULT_SESSION, seen),
    );
    const { user } = render();
    await screen.findByText("kevin@zipstack.com");
    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() =>
      expect(toasts).toContainEqual(
        expect.objectContaining({
          kind: "error",
          title: "Too many events to export",
          requestId: expect.any(String),
        }),
      ),
    );
  });

  it("reports any other failure with the server's message", async () => {
    const toasts = captureToasts();
    mockApi(
      http.get(EXPORT, () =>
        HttpResponse.json({ message: "Export broke." }, { status: 500 }),
      ),
      ...auditHandlers(DEFAULT_SESSION, seen),
    );
    const { user } = render();
    await screen.findByText("kevin@zipstack.com");
    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() =>
      expect(toasts).toContainEqual(
        expect.objectContaining({
          title: "Could not export the audit log",
          description: "Export broke.",
        }),
      ),
    );
  });
});
