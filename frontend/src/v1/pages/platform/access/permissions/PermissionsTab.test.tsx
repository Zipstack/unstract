import { act, screen, waitFor, within } from "@testing-library/react";
import { Toaster } from "@v1/components/ui/feedback";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import {
  apiPath,
  DEFAULT_SESSION,
  delay,
  HttpResponse,
  http,
  makeSession,
  mockApi,
  renderV1,
} from "@v1/test";
import {
  type CapabilitiesFixture,
  capabilityFixtures,
  capabilityHandlers,
} from "@v1/test/fixtures/capabilities";
import { describe, expect, it } from "vitest";
import { PermissionsTab } from "./PermissionsTab";

const MEMBER = makeSession({ role: "user" });
const URL = apiPath(DEFAULT_SESSION, "/organization/capabilities/");

function setup(options: CapabilitiesFixture = {}, session = DEFAULT_SESSION) {
  const seen: string[] = [];
  mockApi(...capabilityHandlers(session, { ...options, seen }));
  const view = renderV1(
    <>
      <PermissionsTab segments={<nav aria-label="Access sections" />} />
      <Toaster />
    </>,
    { session },
  );
  return { ...view, seen };
}

/** The rows after a PATCH of `body` alone was applied to the fixtures. */
const echo = (body: Record<string, string>) =>
  capabilityFixtures.map((row) =>
    body[row.key] ? { ...row, setting: body[row.key] } : row,
  );

/**
 * Holds each PATCH until the test releases it; the numbered ones in
 * `failing` (from 1) then answer 500 "Save <n> failed.".
 */
function holdPatches(failing: readonly number[] = []) {
  const bodies: Record<string, string>[] = [];
  const gates: (() => void)[] = [];
  mockApi(
    http.patch(URL, async ({ request }) => {
      const body = (await request.json()) as Record<string, string>;
      bodies.push(body);
      const n = bodies.length;
      await new Promise<void>((resolve) => gates.push(resolve));
      return failing.includes(n)
        ? HttpResponse.json({ detail: `Save ${n} failed.` }, { status: 500 })
        : HttpResponse.json({ capabilities: echo(body) });
    }),
  );
  return {
    bodies,
    release: async (n: number) => {
      await waitFor(() => expect(gates.length).toBeGreaterThanOrEqual(n));
      act(() => gates[n - 1]());
    },
  };
}

const headline = () => screen.findByTestId("platform-permissions-headline");
const group = (key: string) =>
  screen.getByTestId(`platform-permission-${key}-setting`);
const option = (key: string, label: "Admins only" | "Any member") =>
  within(group(key)).getByRole("radio", { name: label });

describe("Permissions", () => {
  it("states the position and lists the seven capabilities in the design's order and wording", async () => {
    const { container } = setup();
    expect(await headline()).toHaveTextContent(
      "Six of seven capabilities are admin-only",
    );
    expect(
      screen.getByText(
        "Two of these were loose toggles at the bottom of Platform Settings; the rest had no control at all.",
      ),
    ).toBeVisible();
    expect(
      screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent),
    ).toEqual([
      "Create LLM adapters",
      "Create connectors",
      "Create vector DB, embedding and text extractor adapters",
      "Create and rotate API keys",
      "Invite members and change roles",
      "Change platform defaults",
      "Delete workflows and deployments",
    ]);
    // The backend's description: what the setting actually grants.
    expect(
      screen.getByText("Change the organisation's notification settings."),
    ).toBeVisible();
    expect(option("create_connectors", "Admins only")).toBeChecked();
    expect(option("create_other_adapters", "Any member")).toBeChecked();
    // Each control is named by its row.
    expect(screen.getByRole("radiogroup", { name: "Create connectors" })).toBe(
      group("create_connectors"),
    );
    // The segment switch sits between the band and the rows.
    const nav = screen.getByRole("navigation", { name: "Access sections" });
    expect(
      (await headline()).compareDocumentPosition(nav) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      nav.compareDocumentPosition(
        screen.getByTestId("platform-permissions-rows"),
      ) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    await expect(container).toHaveNoA11yViolations();
  });

  it("saves a change at once, confirms it and recounts", async () => {
    const { user, seen } = setup();
    await headline();
    await user.click(option("create_connectors", "Any member"));
    expect(
      await screen.findByText("Create connectors is now open to any member"),
    ).toBeVisible();
    expect(seen).toContain(`PATCH ${URL} {"create_connectors":"any_member"}`);
    expect(option("create_connectors", "Any member")).toBeChecked();
    expect(await headline()).toHaveTextContent(
      "Five of seven capabilities are admin-only",
    );
    await user.click(option("create_connectors", "Admins only"));
    expect(
      await screen.findByText("Create connectors is now admin-only"),
    ).toBeVisible();
    expect(await headline()).toHaveTextContent(
      "Six of seven capabilities are admin-only",
    );
  });

  it("shows the new setting while it saves", async () => {
    const { user } = setup();
    await headline();
    mockApi(
      http.patch(URL, async () => {
        await delay("infinite");
        return HttpResponse.json({});
      }),
    );
    await user.click(option("manage_members", "Any member"));
    expect(option("manage_members", "Any member")).toBeChecked();
  });

  it("sends quick changes one at a time, in order, and ends on the last", async () => {
    const { user, queryClient } = setup();
    await headline();
    const held = holdPatches();
    await user.click(option("create_connectors", "Any member"));
    await user.click(option("create_connectors", "Admins only"));
    expect(option("create_connectors", "Admins only")).toBeChecked();
    // The second waits for the first, so the server applies them in order.
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(held.bodies).toHaveLength(1);
    await held.release(1);
    await waitFor(() => expect(held.bodies).toHaveLength(2));
    // The first's reply does not replace the newer choice on screen.
    expect(option("create_connectors", "Admins only")).toBeChecked();
    await held.release(2);
    await waitFor(() => expect(queryClient.isMutating()).toBe(0));
    expect(held.bodies).toEqual([
      { create_connectors: "any_member" },
      { create_connectors: "admins_only" },
    ]);
    expect(option("create_connectors", "Admins only")).toBeChecked();
    expect(
      screen.getByText("Create connectors is now open to any member"),
    ).toBeVisible();
    expect(
      screen.getByText("Create connectors is now admin-only"),
    ).toBeVisible();
  });

  it("when every quick change fails, goes back to what the server holds", async () => {
    const { user, queryClient } = setup();
    await headline();
    const held = holdPatches([1, 2, 3]);
    await user.click(option("create_connectors", "Any member"));
    await user.click(option("create_connectors", "Admins only"));
    await user.click(option("create_connectors", "Any member"));
    await held.release(1);
    // The next starts once the first has settled. An earlier failure leaves
    // the newer choice alone.
    await waitFor(() => expect(held.bodies).toHaveLength(2));
    expect(screen.getByText("Save 1 failed.")).toBeVisible();
    expect(option("create_connectors", "Any member")).toBeChecked();
    await held.release(2);
    await held.release(3);
    await waitFor(() => expect(queryClient.isMutating()).toBe(0));
    expect(option("create_connectors", "Admins only")).toBeChecked();
    expect(await headline()).toHaveTextContent(
      "Six of seven capabilities are admin-only",
    );
  });

  it("goes back to the server's value, not to an earlier unsaved choice", async () => {
    const { user, queryClient } = setup();
    await headline();
    const held = holdPatches([1, 2]);
    await user.click(option("create_connectors", "Any member"));
    await user.click(option("create_connectors", "Admins only"));
    await held.release(1);
    await held.release(2);
    await waitFor(() => expect(queryClient.isMutating()).toBe(0));
    expect(option("create_connectors", "Admins only")).toBeChecked();
  });

  it("when the last change fails, goes back to an earlier one that saved", async () => {
    const { user, queryClient } = setup();
    await headline();
    const held = holdPatches([2]);
    await user.click(option("create_connectors", "Any member"));
    await user.click(option("create_connectors", "Admins only"));
    await held.release(1);
    await held.release(2);
    await waitFor(() => expect(queryClient.isMutating()).toBe(0));
    expect(await screen.findByText("Save 2 failed.")).toBeVisible();
    expect(option("create_connectors", "Any member")).toBeChecked();
  });

  it("confirms each of two rows changed quickly", async () => {
    const { user, queryClient } = setup();
    await headline();
    await user.click(option("create_connectors", "Any member"));
    await user.click(option("manage_members", "Any member"));
    await waitFor(() => expect(queryClient.isMutating()).toBe(0));
    expect(
      screen.getByText("Create connectors is now open to any member"),
    ).toBeVisible();
    expect(
      screen.getByText(
        "Invite members and change roles is now open to any member",
      ),
    ).toBeVisible();
    expect(await headline()).toHaveTextContent(
      "Four of seven capabilities are admin-only",
    );
  });

  it("puts the previous setting back and reports the error when the save fails", async () => {
    const { user, seen } = setup({ patchStatus: 500 });
    await headline();
    await user.click(option("create_llm_adapters", "Any member"));
    expect(
      await screen.findByText("Could not save the setting."),
    ).toBeVisible();
    await waitFor(() =>
      expect(option("create_llm_adapters", "Admins only")).toBeChecked(),
    );
    expect(await headline()).toHaveTextContent(
      "Six of seven capabilities are admin-only",
    );
    expect(seen.filter((s) => s.startsWith("PATCH"))).toHaveLength(1);
    expect(
      screen.queryByText("Create LLM adapters is now open to any member"),
    ).toBeNull();
  });

  it("does not offer Any member for a capability the backend cannot open yet", async () => {
    setup({
      rows: capabilityFixtures.map((row) =>
        row.key === "manage_api_keys" ? { ...row, configurable: false } : row,
      ),
    });
    await headline();
    expect(option("manage_api_keys", "Any member")).toBeDisabled();
    expect(option("manage_members", "Any member")).toBeEnabled();
  });

  it("shows members the rows read-only", async () => {
    const { container, user, seen } = setup({}, MEMBER);
    expect(await headline()).toHaveTextContent(
      "Six of seven capabilities are admin-only",
    );
    for (const radio of screen.getAllByRole("radio")) {
      expect(radio).toBeDisabled();
    }
    expect(option("create_other_adapters", "Any member")).toBeChecked();
    await user.click(option("create_connectors", "Any member"));
    expect(option("create_connectors", "Admins only")).toBeChecked();
    expect(seen.filter((s) => s.startsWith("PATCH"))).toEqual([]);
    await expect(container).toHaveNoA11yViolations();
  });

  it("shows the error in the tab when the settings cannot be read", async () => {
    setup({ listStatus: 500 });
    const alert = await screen.findByTestId(STATE_TEST_IDS.error);
    expect(alert).toHaveTextContent("Capabilities unavailable.");
    expect(screen.queryByTestId("platform-permissions-headline")).toBeNull();
    expect(
      screen.getByRole("navigation", { name: "Access sections" }),
    ).toBeInTheDocument();
  });
});
