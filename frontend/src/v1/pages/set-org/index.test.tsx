import { screen, waitFor } from "@testing-library/react";
import type { Organization } from "@v1/services/organizations";
import { type SessionLoad, sessionKeys } from "@v1/services/session";
import {
  createTestQueryClient,
  HttpResponse,
  http,
  mockApi,
  renderV1,
} from "@v1/test";
import { Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SetOrgPage } from "./index";

const signOutAndLeave = vi.hoisted(() => vi.fn<() => Promise<void>>());
vi.mock("@v1/services/session", async (actual) => ({
  ...(await actual<typeof import("@v1/services/session")>()),
  signOutAndLeave,
}));

const ACME: Organization = {
  id: "org_a",
  name: "acme",
  display_name: "Acme Corp",
  role: "admin",
  member_count: 12,
};
// No role, member count or region: unknown, not zero.
const BARE: Organization = {
  id: "org_b",
  name: "globex",
  display_name: "Globex",
};

const CHOICE: SessionLoad = {
  kind: "choose-organization",
  email: "ada@example.com",
  switchViaLogin: false,
  organizations: [ACME, BARE],
};

function open(
  load: SessionLoad = CHOICE,
  theme: "light" | "dark" | "unstract" = "light",
) {
  const queryClient = createTestQueryClient();
  queryClient.setQueryData(sessionKeys.current(), load);
  return renderV1(
    <Routes>
      <Route path="/setOrg" element={<SetOrgPage />} />
      <Route path="/landing" element={<p>sign-in page</p>} />
    </Routes>,
    { route: "/setOrg", session: null, queryClient, theme },
  );
}

const button = (name: string) => screen.getByRole("button", { name });
const setCalls: string[] = [];
let assign: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  setCalls.length = 0;
  signOutAndLeave.mockReset().mockResolvedValue();
  assign = vi
    .spyOn(window.location, "assign")
    .mockImplementation(() => undefined);
  mockApi(
    http.post("/api/v1/organization/:id/set", ({ params }) => {
      setCalls.push(String(params.id));
      return HttpResponse.json({});
    }),
  );
});
afterEach(() => vi.restoreAllMocks());

describe("the organisation picker", () => {
  it("lists the organisations, the first chosen, and omits what is unknown", () => {
    open();
    expect(
      screen.getByRole("heading", { level: 1, name: "Choose an organisation" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Signed in as ada@example.com")).toBeVisible();
    expect(screen.getByRole("radio", { name: /Acme Corp/ })).toBeChecked();
    expect(screen.getByText("12 members")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Globex" })).not.toBeChecked();
    expect(screen.getAllByText(/member/)).toHaveLength(1);
    expect(screen.queryByText(/create/i)).not.toBeInTheDocument();
  });

  it("sets the chosen organisation, then opens the user's home", async () => {
    const { user } = open();
    await user.click(screen.getByText("Globex"));
    await user.click(button("Continue"));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/landing"));
    expect(setCalls).toEqual(["org_b"]);
  });

  it("chooses with the keyboard", async () => {
    const { user } = open();
    await user.tab();
    expect(screen.getByRole("radio", { name: /Acme Corp/ })).toHaveFocus();
    // Held: Radix selects on the focus that follows, while the key is down.
    await user.keyboard("{ArrowDown>}");
    await waitFor(() =>
      expect(screen.getByRole("radio", { name: "Globex" })).toBeChecked(),
    );
    await user.keyboard("{/ArrowDown}");
    await user.tab();
    expect(button("Continue")).toHaveFocus();
  });

  it("chooses through a login where the session says so", async () => {
    const { user } = open({ ...CHOICE, switchViaLogin: true });
    await user.click(button("Continue"));
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign.mock.calls[0][0]).toMatch(/^\/api\/v1\/login\?.*org_a/);
    expect(setCalls).toEqual([]);
  });

  it("keeps the list when choosing fails, with the request ID, and lets the user retry", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi(
      http.post(
        "/api/v1/organization/:id/set",
        () =>
          HttpResponse.json(
            { message: "boom" },
            { status: 500, headers: { "X-Request-ID": "req-7" } },
          ),
        { once: true },
      ),
    );
    const { user } = open();
    await user.click(button("Continue"));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not open Acme Corp. Try again.");
    expect(alert).toHaveTextContent("req-7");
    expect(assign).not.toHaveBeenCalled();
    await user.click(button("Continue"));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/landing"));
  });

  it("says when access to the organisation was removed", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi(
      http.post("/api/v1/organization/:id/set", () =>
        HttpResponse.json({ message: "no" }, { status: 403 }),
      ),
    );
    const { user } = open();
    await user.click(button("Continue"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "You no longer have access to Acme Corp.",
    );
  });

  it("signs out", async () => {
    const { user } = open();
    await user.click(button("Sign out"));
    expect(signOutAndLeave).toHaveBeenCalledTimes(1);
    expect(button("Continue")).toBeDisabled();
  });

  it("sends a visitor with nothing to choose to the sign-in page", () => {
    open({ kind: "guest" } as SessionLoad);
    expect(screen.getByText("sign-in page")).toBeInTheDocument();
  });

  it.each([
    "light",
    "dark",
    "unstract",
  ] as const)("passes the accessibility scan in %s", async (theme) => {
    const { container } = open(CHOICE, theme);
    await expect(container).toHaveNoA11yViolations();
  });
});
