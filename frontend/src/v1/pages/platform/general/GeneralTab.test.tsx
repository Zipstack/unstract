import { act, screen, waitFor, within } from "@testing-library/react";
import { Toaster } from "@v1/components/ui/feedback";
import { organizationKeys } from "@v1/services/organization";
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
  type PlatformFixture,
  platformHandlers,
} from "@v1/test/fixtures/platform";
import { describe, expect, it, vi } from "vitest";
import { GeneralTab } from "./GeneralTab";

const MEMBER = makeSession({
  role: "user",
  user: { id: "5", email: "ken@example.com" },
});

function setup(options: PlatformFixture = {}, session = DEFAULT_SESSION) {
  const seen: string[] = [];
  mockApi(...platformHandlers(session, { ...options, seen }));
  const view = renderV1(
    <>
      <GeneralTab />
      <Toaster />
    </>,
    { session },
  );
  return { ...view, seen };
}

const interval = () =>
  screen.findByRole("textbox", { name: "Interval (minutes)" });
const status = () => screen.getByTestId("platform-save-status");

describe("Organisation", () => {
  it("shows the organisation, the user's role and the version, all fixed", async () => {
    vi.stubGlobal("RUNTIME_CONFIG", { version: "v0.176.0" });
    const { container } = setup({ region: "us-central" });
    expect(await screen.findByTestId("platform-org-name")).toHaveValue(
      "Example Org",
    );
    expect(screen.getByTestId("platform-org-id")).toHaveValue("org_example");
    expect(await screen.findByTestId("platform-org-region")).toHaveValue(
      "us-central",
    );
    expect(
      screen.getByText(
        "Region and ID are fixed when the organisation is created.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByTestId("platform-your-role")).toHaveValue("Admin");
    expect(screen.getByTestId("platform-version")).toHaveValue("v0.176.0");
    for (const id of ["platform-org-name", "platform-org-id"]) {
      expect(screen.getByTestId(id)).toHaveAttribute("readonly");
    }
    await interval();
    await expect(container).toHaveNoA11yViolations();
  });

  it("falls back to the URL name when the organisation has no display name", async () => {
    setup({ organization: { display_name: "" } });
    expect(await screen.findByTestId("platform-org-name")).toHaveValue(
      "example-org",
    );
  });

  it("leaves Region out where the organisation has none (OSS, on-prem)", async () => {
    setup();
    await screen.findByTestId("platform-org-id");
    expect(screen.queryByTestId("platform-org-region")).toBeNull();
    expect(
      screen.getByText("The ID is fixed when the organisation is created."),
    ).toBeInTheDocument();
    expect(screen.getByTestId("platform-version")).toHaveValue("Not reported");
  });
});

describe("Notifications, with the unsaved-change bar", () => {
  it("starts with no changes and Save off", async () => {
    setup();
    expect(await interval()).toHaveValue("5");
    expect(status()).toHaveTextContent("No changes");
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Discard" })).toBeNull();
  });

  it("says what it was, and Discard puts it back", async () => {
    const { user, seen } = setup();
    const field = await interval();
    await user.clear(field);
    await user.type(field, "15");
    expect(status()).toHaveTextContent("Unsaved · was 5");
    await user.click(screen.getByRole("button", { name: "Discard" }));
    expect(field).toHaveValue("5");
    expect(status()).toHaveTextContent("No changes");
    expect(seen.filter((s) => s.startsWith("PATCH"))).toEqual([]);
  });

  it("saves the interval in seconds and settles back to no changes", async () => {
    const { user, seen } = setup();
    const field = await interval();
    await user.clear(field);
    await user.type(field, "15");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText("Notification interval saved"),
    ).toBeVisible();
    expect(seen).toContain(
      `PATCH /api/v1/unstract/org-1/notifications/settings/ {"club_interval_seconds":900}`,
    );
    expect(status()).toHaveTextContent("No changes");
    expect(field).toHaveValue("15");
  });

  it.each([
    ["0"],
    ["121"],
    ["1.5"],
    ["abc"],
  ])("refuses %s minutes and keeps Save off", async (value) => {
    const { user } = setup();
    const field = await interval();
    await user.clear(field);
    await user.type(field, value);
    await user.tab();
    expect(
      await screen.findByText("Enter a whole number of minutes from 1 to 120."),
    ).toBeVisible();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  });

  it("keeps the saved value in the cache, so General opens with it again", async () => {
    const { user, queryClient } = setup();
    const field = await interval();
    await user.clear(field);
    await user.type(field, "15");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByText("Notification interval saved");
    expect(queryClient.getQueryData(organizationKeys.notifications())).toEqual({
      club_interval_seconds: 900,
    });
  });

  it("takes a newer value a refetch brings while the form is untouched", async () => {
    const { queryClient } = setup({
      notificationSeconds: 300,
      notificationSecondsLater: 600,
    });
    const field = await interval();
    await act(() => queryClient.refetchQueries());
    await waitFor(() => expect(field).toHaveValue("10"));
    expect(status()).toHaveTextContent("No changes");
  });

  it("keeps the user's change when a refetch brings a newer value", async () => {
    const { user, queryClient } = setup({
      notificationSeconds: 300,
      notificationSecondsLater: 600,
    });
    const field = await interval();
    await user.clear(field);
    await user.type(field, "15");
    await act(() => queryClient.refetchQueries());
    await waitFor(() =>
      expect(
        queryClient.getQueryData(organizationKeys.notifications()),
      ).toEqual({ club_interval_seconds: 600 }),
    );
    // The form has rendered with the newer value.
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(field).toHaveValue("15");
  });

  it("when someone else saved since it loaded, the later save wins and says so", async () => {
    const { user, seen } = setup({
      notificationSeconds: 300,
      notificationSecondsLater: 1800,
    });
    const field = await interval();
    await user.clear(field);
    await user.type(field, "15");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText("This page was updated by someone else"),
    ).toBeVisible();
    expect(
      screen.getByText(
        "They set the interval to 30 minutes; your save replaced it.",
      ),
    ).toBeVisible();
    expect(seen.filter((s) => s.startsWith("PATCH"))).toHaveLength(1);
    expect(field).toHaveValue("15");
  });

  it("shows a failed save under the field and keeps the change", async () => {
    const { user } = setup();
    mockApi(
      http.patch(apiPath(DEFAULT_SESSION, "/notifications/settings/"), () =>
        HttpResponse.json(
          {
            type: "validation_error",
            errors: [
              {
                code: "invalid",
                detail: "Ensure this value is less than or equal to 7200.",
                attr: "club_interval_seconds",
              },
            ],
          },
          { status: 400 },
        ),
      ),
    );
    const field = await interval();
    await user.clear(field);
    await user.type(field, "15");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText(
        "club_interval_seconds: Ensure this value is less than or equal to 7200.",
      ),
    ).toBeVisible();
    expect(status()).toHaveTextContent("Unsaved · was 5");
    expect(screen.getByRole("button", { name: "Save changes" })).toBeEnabled();
  });
});

describe("a member", () => {
  it("reads General with the read-only banner, and neither reads nor changes the interval", async () => {
    const { container, seen } = setup({}, MEMBER);
    const banner = await screen.findByTestId("platform-read-only");
    expect(
      within(banner).getByRole("heading", {
        name: "You can see this page, but not change it",
      }),
    ).toBeVisible();
    expect(
      await within(banner).findByText(
        /Ask ada@example.com or one of the other 2 admins\./,
      ),
    ).toBeVisible();
    const request = within(banner).getByRole("link", {
      name: "Request access",
    });
    expect(request.getAttribute("href")).toMatch(
      /^mailto:ada%40example.com,grace%40example.com,linus%40example.com\?subject=/,
    );
    expect(
      screen.getByText("Only admins can see and change the interval."),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
    expect(screen.getByTestId("platform-your-role")).toHaveValue("Member");
    // Everything else has loaded by now (the members named above).
    expect(seen.some((s) => s.includes("notifications"))).toBe(false);
    await expect(container).toHaveNoA11yViolations();
  });

  const admin = (id: string, email: string) => ({
    id,
    email,
    role: "admin",
    is_admin: true,
    is_service_account: false,
  });

  it.each([
    [[], "Ask an admin of this organisation.", null],
    [
      [admin("2", "grace@example.com")],
      "Ask grace@example.com.",
      "mailto:grace%40example.com?",
    ],
    [
      // The signed-in user is never among those to ask.
      [admin("5", "ken@example.com"), admin("2", "grace@example.com")],
      "Ask grace@example.com.",
      "mailto:grace%40example.com?",
    ],
  ])("names whom to ask from the admins %#", async (members, text, mailto) => {
    setup({ members }, MEMBER);
    const banner = await screen.findByTestId("platform-read-only");
    await within(banner).findByText(new RegExp(text.replaceAll(".", "\\.")));
    const link = within(banner).queryByRole("link", { name: "Request access" });
    if (mailto) {
      expect(link?.getAttribute("href")).toContain(mailto);
    } else {
      expect(link).toBeNull();
    }
  });

  it("changes the interval when the organisation opened platform defaults to members", async () => {
    setup(
      {
        capabilities: [
          { key: "change_platform_defaults", allowed_for_me: true },
        ],
      },
      MEMBER,
    );
    expect(await interval()).toHaveValue("5");
    expect(screen.queryByTestId("platform-read-only")).toBeNull();
  });
});
