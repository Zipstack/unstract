import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

/**
 * Manage Users is mounted by two products: Unstract under `/:orgName/users`
 * and LLMWhisperer under `/llm-whisperer/:orgName/users`. Every hop between
 * the list, invite and edit pages has to stay inside the product it started
 * in. These pages used to build absolute `/${orgName}/users/...` URLs, which
 * threw an LLMWhisperer admin back into the Unstract app.
 *
 * Unlike Users.test.jsx this runs the real router, so the assertions are on
 * the URL the navigation resolves to, not on the arguments it was given.
 */

const MEMBERS = [
  { id: "1", email: "grace@example.com", role: "unstract_user" },
];
const ROLES = [
  { id: "r-admin", name: "unstract_admin" },
  { id: "r-user", name: "unstract_user" },
];

vi.mock("../../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => (options) => {
    if (options.url.endsWith("/roles")) {
      return Promise.resolve({ data: { members: ROLES } });
    }
    if (options.url.endsWith("/users/invite/")) {
      return Promise.resolve({ data: { message: [{ status: "success" }] } });
    }
    return Promise.resolve({ data: { members: MEMBERS } });
  },
}));

vi.mock("../../../hooks/useExceptionHandler.jsx", () => ({
  useExceptionHandler: () => (_err, fallback) => ({ content: fallback }),
}));

vi.mock("../../../hooks/usePostHogEvents.js", () => ({
  default: () => ({ setPostHogCustomEvent: () => undefined }),
}));

const setAlertDetails = vi.fn();

vi.mock("../../../store/alert-store", () => ({
  useAlertStore: () => ({ setAlertDetails }),
}));

vi.mock("../../../store/session-store", () => ({
  useSessionStore: () => ({
    sessionDetails: { orgId: "org-1", orgName: "my-org", csrfToken: "tok" },
  }),
}));

const { Users } = await import("./Users.jsx");
const { InviteEditUser } = await import("../invite/InviteEditUser.jsx");

function CurrentPath() {
  const location = useLocation();
  return <output data-testid="path">{location.pathname}</output>;
}

const userRoutes = (
  <>
    <Route path="users" element={<Users />} />
    <Route path="users/invite" element={<InviteEditUser />} />
    <Route path="users/edit" element={<InviteEditUser />} />
  </>
);

/** Mirrors how each product nests the pages under its org route. */
function renderAt(entry) {
  render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="llm-whisperer">
          <Route path=":orgName">{userRoutes}</Route>
        </Route>
        <Route path=":orgName">{userRoutes}</Route>
      </Routes>
      <CurrentPath />
    </MemoryRouter>,
  );
}

const path = () => screen.getByTestId("path").textContent;

describe.each([
  ["Unstract", "/my-org/users"],
  ["LLMWhisperer", "/llm-whisperer/my-org/users"],
])("Manage Users navigation in %s", (_product, usersPath) => {
  it("opens the invite page in the same product", async () => {
    renderAt(usersPath);
    await screen.findByText("grace@example.com");

    fireEvent.click(screen.getByText("Invite User"));

    expect(path()).toBe(`${usersPath}/invite`);
    await screen.findByPlaceholderText("Email");
  });

  it("opens the edit page in the same product", async () => {
    renderAt(usersPath);
    await screen.findByText("grace@example.com");
    const row = screen.getByText("grace@example.com").closest("tr");
    fireEvent.pointerDown(row.querySelector(".ant-dropdown-trigger"), {
      button: 0,
      ctrlKey: false,
      pointerType: "mouse",
    });

    fireEvent.click(await screen.findByText("Edit"));

    expect(path()).toBe(`${usersPath}/edit`);
    await screen.findByDisplayValue("grace@example.com");
  });

  it("returns to the list after a successful invite", async () => {
    renderAt(`${usersPath}/invite`);
    fireEvent.change(await screen.findByPlaceholderText("Email"), {
      target: { value: "new@example.com" },
    });

    fireEvent.click(screen.getByText("Invite"));

    await screen.findByText("grace@example.com");
    expect(path()).toBe(usersPath);
  });

  it("sends an edit page opened without a user back to the list", async () => {
    setAlertDetails.mockClear();
    renderAt(`${usersPath}/edit`);

    await screen.findByText("grace@example.com");
    expect(path()).toBe(usersPath);
    // The redirect must not leave a role lookup behind: it reads the missing
    // user's role and raised "Failed to load user roles" over the list.
    expect(setAlertDetails).not.toHaveBeenCalled();
  });
});
