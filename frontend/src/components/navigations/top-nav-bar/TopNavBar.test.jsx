import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axios from "axios";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useAlertStore } from "../../../store/alert-store.js";
import { useSessionStore } from "../../../store/session-store.js";
import { ConfirmHost } from "../../widgets/confirm-modal/ConfirmHost.jsx";
import { resetConfirm } from "../../widgets/confirm-modal/confirmStore.js";

vi.mock("axios");

/*
 * The logos are `*.svg?react` imports, which only become components once
 * vite-plugin-svgr runs; it is not in the test pipeline.
 */
vi.mock("../../../assets/index.js", () => ({
  UnstractLogo: () => <span />,
  UnstractBlackLogo: () => <span />,
}));

/*
 * Absent plugins resolve to `export default {}` under vitest (the build throws
 * instead). TopNavBar reads TrialDaysInfo from `default`, so `{}` would reach
 * React as an element type; leave it undefined, as in an OSS build.
 */
vi.mock(
  "../../../plugins/unstract-subscription/components/TrialDaysInfo.jsx",
  () => ({ default: undefined }),
);

// Navigating away would end the test page; the URL is covered in
// helpers/orgSwitchLogin.test.js.
vi.mock("../../../helpers/orgSwitchLogin.js", () => ({
  switchOrgViaLogin: vi.fn(),
}));

// Leaving the page would end the test; what it leaves for is covered in
// hooks/useLogout.test.js.
const { logout } = vi.hoisted(() => ({ logout: vi.fn() }));
vi.mock("../../../hooks/useLogout.js", () => ({ default: () => logout }));

const { TopNavBar } = await import("./TopNavBar.jsx");
const { switchOrgViaLogin } = await import(
  "../../../helpers/orgSwitchLogin.js"
);

const ORGS = [
  { id: "org-a", display_name: "Org A" },
  { id: "org-b", display_name: "Org B" },
];

function renderTopNavBar() {
  render(
    <MemoryRouter initialEntries={["/org-a/dashboard"]}>
      <TopNavBar />
      <ConfirmHost />
    </MemoryRouter>,
  );
}

async function openSwitchOrg(user) {
  await user.click(screen.getByTestId("top-navbar-avatar-menu"));
  // The label's element is the nested Dropdown's trigger, which fills the row;
  // the menuitem around it is the parent menu's.
  await screen.findByRole("menuitem", { name: "Switch Org" });
  await user.click(screen.getByText("Switch Org"));
}

beforeEach(() => {
  useAlertStore.setState({ alertDetails: {} });
  useSessionStore.setState({
    sessionDetails: {
      isLoggedIn: true,
      name: "Test User",
      orgName: "org-a",
      orgId: "org-a",
      csrfToken: "csrf",
      allOrganization: ORGS,
    },
  });
});

afterEach(() => {
  resetConfirm();
  vi.clearAllMocks();
});

/*
 * Switch Org is a Dropdown nested inside a row of the profile Dropdown. The
 * org list opens on pointerdown, and the click that follows would select the
 * parent row -- closing the profile menu and unmounting the org list before
 * anything could be picked. These go through user-event's full pointer
 * sequence, which is what a real mouse sends.
 */
describe("TopNavBar Switch Org", () => {
  it("keeps the org list open after a real click", async () => {
    const user = userEvent.setup();
    renderTopNavBar();

    await openSwitchOrg(user);

    expect(await screen.findByText("Org B")).toBeVisible();
    // The profile menu must still be mounted -- the bug unmounted it, taking
    // the org list with it. (Radix aria-hides it while the org list is open.)
    expect(
      screen.getByRole("menuitem", { name: "Switch Org", hidden: true }),
    ).toBeInTheDocument();
  });

  it("switches to the organization picked from the list", async () => {
    axios.mockResolvedValue({});
    const user = userEvent.setup();
    renderTopNavBar();

    await openSwitchOrg(user);
    await user.click(await screen.findByText("Org B"));
    expect(
      await screen.findByText("Want to switch to Org B?"),
    ).toBeInTheDocument();
    expect(useAlertStore.getState().alertDetails).toEqual({});
    await user.click(screen.getByRole("button", { name: "Confirm" }));

    expect(axios).toHaveBeenCalledWith(
      expect.objectContaining({
        method: "POST",
        url: "/api/v1/organization/org-b/set",
      }),
    );
  });

  it("asks to switch when a keyboard user picks another org", async () => {
    axios.mockResolvedValue({});
    const user = userEvent.setup();
    renderTopNavBar();

    await openSwitchOrg(user);
    const otherOrg = await screen.findByRole("menuitem", { name: "Org B" });
    otherOrg.focus();
    await user.keyboard("{Enter}");
    expect(
      await screen.findByText("Want to switch to Org B?"),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm" }));

    expect(axios).toHaveBeenCalledWith(
      expect.objectContaining({
        method: "POST",
        url: "/api/v1/organization/org-b/set",
      }),
    );
  });

  it("keeps the local switch on a session without the login flag", async () => {
    axios.mockResolvedValue({});
    const user = userEvent.setup();
    renderTopNavBar();

    await openSwitchOrg(user);
    await user.click(await screen.findByText("Org B"));
    await user.click(await screen.findByRole("button", { name: "Confirm" }));

    expect(axios).toHaveBeenCalledTimes(1);
    expect(switchOrgViaLogin).not.toHaveBeenCalled();
  });

  it("logs in again naming the organization when the session asks", async () => {
    useSessionStore.setState({
      sessionDetails: {
        ...useSessionStore.getState().sessionDetails,
        orgSwitchViaLogin: true,
      },
    });
    const user = userEvent.setup();
    renderTopNavBar();

    await openSwitchOrg(user);
    await user.click(await screen.findByText("Org B"));
    await user.click(await screen.findByRole("button", { name: "Confirm" }));

    expect(switchOrgViaLogin).toHaveBeenCalledWith("org-b");
    expect(axios).not.toHaveBeenCalled();
  });
});

describe("TopNavBar current org", () => {
  it("names the selected org in the bar", () => {
    renderTopNavBar();

    expect(screen.getByTestId("top-navbar-org-name")).toHaveTextContent(
      "Org A",
    );
  });

  it("names the org the session points at, not the first in the list", () => {
    useSessionStore.setState({
      sessionDetails: {
        ...useSessionStore.getState().sessionDetails,
        orgName: "org-b",
        orgId: "org-b",
      },
    });
    renderTopNavBar();

    expect(screen.getByTestId("top-navbar-org-name")).toHaveTextContent(
      "Org B",
    );
  });

  it("shows no org name in the open-source build", () => {
    useSessionStore.setState({
      sessionDetails: {
        ...useSessionStore.getState().sessionDetails,
        orgName: "mock_org",
        orgId: "mock_org",
        allOrganization: [{ id: "mock_org", display_name: "mock_org" }],
      },
    });
    renderTopNavBar();

    expect(screen.queryByTestId("top-navbar-org-name")).not.toBeInTheDocument();
  });

  it("tells a keyboard user they are already in the org", async () => {
    const user = userEvent.setup();
    renderTopNavBar();

    await openSwitchOrg(user);
    const currentOrg = await screen.findByRole("menuitem", { name: "Org A" });
    currentOrg.focus();
    await user.keyboard("{Enter}");

    expect(useAlertStore.getState().alertDetails).toMatchObject({
      type: "error",
      content: "You are already in Org A",
    });
    expect(
      screen.queryByText("Want to switch to Org A?"),
    ).not.toBeInTheDocument();
    expect(axios).not.toHaveBeenCalled();
  });

  it("tells a mouse user they are already in the org", async () => {
    const user = userEvent.setup();
    renderTopNavBar();

    await openSwitchOrg(user);
    // "Org A" is also the bar's label; pick the list entry.
    await user.click(await screen.findByRole("menuitem", { name: "Org A" }));

    expect(useAlertStore.getState().alertDetails).toMatchObject({
      type: "error",
      content: "You are already in Org A",
    });
    expect(
      screen.queryByText("Want to switch to Org A?"),
    ).not.toBeInTheDocument();
    expect(axios).not.toHaveBeenCalled();
  });
});

describe("TopNavBar layout", () => {
  it("sizes the right-hand group to its content on one row", () => {
    renderTopNavBar();
    const col = screen
      .getByTestId("top-navbar-avatar-menu")
      .closest(".ant-col");
    expect(col.style.width).toBe("");
    expect(col.closest(".topNav")).not.toHaveClass("flex-wrap");

    // A fixed-span centre column would push the right group off the row.
    const centre = document.querySelector(".top-nav-alert-col");
    expect(centre.style.flex).toMatch(/^1 1 0(px)?$/);
    expect(centre.style.width).toBe("");
    expect(centre.className).not.toMatch(/ant-col-\d/);
  });
});

describe("TopNavBar sign out of all devices", () => {
  async function chooseIt(user) {
    renderTopNavBar();
    await user.click(screen.getByTestId("top-navbar-avatar-menu"));
    await user.click(
      await screen.findByRole("button", { name: "Sign out of all devices" }),
    );
    expect(
      await screen.findByText(
        "This signs you out everywhere, including this browser.",
      ),
    ).toBeInTheDocument();
  }

  it("sits under Logout", async () => {
    const user = userEvent.setup();
    renderTopNavBar();
    await user.click(screen.getByTestId("top-navbar-avatar-menu"));
    const items = (await screen.findAllByRole("menuitem")).map(
      (item) => item.textContent,
    );
    expect(items.slice(-2)).toEqual(["Logout", "Sign out of all devices"]);
  });

  it("revokes every session after confirming, then logs out to the provider", async () => {
    axios.mockResolvedValue({
      data: { redirect_url: "https://id.example/v2/logout" },
    });
    const user = userEvent.setup();
    await chooseIt(user);
    expect(axios).not.toHaveBeenCalled();

    await user.click(
      screen.getByRole("button", { name: "Sign out everywhere" }),
    );

    expect(axios).toHaveBeenCalledWith({
      method: "POST",
      url: "/api/v1/unstract/org-a/users/sessions/revoke-all/",
      headers: { "X-CSRFToken": "csrf" },
      timeout: 30_000,
    });
    expect(logout).toHaveBeenCalledWith(
      "https://id.example/v2/logout",
      "/landing",
    );
  });

  it("asks to confirm when a keyboard user picks it", async () => {
    const user = userEvent.setup();
    renderTopNavBar();
    await user.click(screen.getByTestId("top-navbar-avatar-menu"));
    const item = (await screen.findAllByRole("menuitem")).find(
      (el) => el.textContent === "Sign out of all devices",
    );

    item.focus();
    await user.keyboard("{Enter}");

    expect(
      await screen.findByText(
        "This signs you out everywhere, including this browser.",
      ),
    ).toBeInTheDocument();
    expect(axios).not.toHaveBeenCalled();
  });

  it("a mouse click opens one confirmation", async () => {
    const user = userEvent.setup();
    await chooseIt(user);

    expect(
      screen.getAllByText(
        "This signs you out everywhere, including this browser.",
      ),
    ).toHaveLength(1);
  });

  it("cancel signs nobody out", async () => {
    const user = userEvent.setup();
    await chooseIt(user);

    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(axios).not.toHaveBeenCalled();
    expect(logout).not.toHaveBeenCalled();
  });

  it("a failed revoke stays signed in and says so", async () => {
    axios.mockRejectedValue(new Error("down"));
    const user = userEvent.setup();
    await chooseIt(user);

    await user.click(
      screen.getByRole("button", { name: "Sign out everywhere" }),
    );

    await vi.waitFor(() =>
      expect(useAlertStore.getState().alertDetails.type).toBe("error"),
    );
    expect(logout).not.toHaveBeenCalled();
  });

  it("is not offered when signed out", async () => {
    useSessionStore.setState({
      sessionDetails: {
        ...useSessionStore.getState().sessionDetails,
        isLoggedIn: false,
      },
    });
    const user = userEvent.setup();
    renderTopNavBar();
    await user.click(screen.getByTestId("top-navbar-avatar-menu"));
    await screen.findByRole("button", { name: "Login" });
    expect(
      screen.queryByRole("button", { name: "Sign out of all devices" }),
    ).not.toBeInTheDocument();
  });
});
