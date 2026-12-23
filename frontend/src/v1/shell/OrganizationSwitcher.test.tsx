import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "@v1/services/errors";
import {
  type Organization,
  OrganizationError,
} from "@v1/services/organizations";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import {
  type CurrentOrganization,
  OrganizationSwitcher,
} from "./OrganizationSwitcher";

const list = vi.fn<() => Promise<Organization[]>>();
const switchTo = vi.fn<(id: string) => Promise<void>>();
vi.mock("@v1/services/organizations", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@v1/services/organizations")>()),
  listOrganizations: () => list(),
  switchOrganization: (id: string) => switchTo(id),
}));

const assign = vi.fn();
beforeEach(() => {
  list.mockReset();
  switchTo.mockReset();
  assign.mockReset();
  vi.stubGlobal("location", {
    ...window.location,
    pathname: "/zipstack/tools/42",
    assign,
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const zipstack: Organization = {
  id: "org_zs",
  name: "zipstack",
  display_name: "Zipstack",
  role: "admin",
  member_count: 40,
  region: "US",
};
const personal: Organization = {
  id: "org_td",
  name: "tanushree",
  display_name: "Tanushree’s organisation",
  role: "admin",
  member_count: 1,
  region: "US",
};
const current = { id: "org_zs", name: "zipstack", displayName: "Zipstack" };

async function open(organization: CurrentOrganization = current) {
  render(<OrganizationSwitcher current={organization} />);
  await userEvent.click(
    screen.getByRole("button", { name: /Organisation: Zipstack/ }),
  );
}

describe("OrganizationSwitcher", () => {
  test("the pill names the current organisation before the list loads", () => {
    list.mockReturnValue(new Promise(() => undefined));
    render(<OrganizationSwitcher current={current} />);
    expect(
      screen.getByRole("button", { name: /Organisation: Zipstack/ }),
    ).toHaveTextContent("Zipstack");
    expect(list).not.toHaveBeenCalled();
  });

  test("lists organisations with role · members · region, current one marked (O01)", async () => {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    expect(
      await screen.findByText(/^you belong to 2 organisations$/i),
    ).toBeInTheDocument();
    const rows = screen.getAllByRole("listitem");
    expect(within(rows[0]).getByText("Zipstack")).toBeInTheDocument();
    expect(
      within(rows[0]).getByText("Admin · 40 members · US"),
    ).toBeInTheDocument();
    expect(within(rows[0]).getByText("Current")).toBeInTheDocument();
    expect(
      within(rows[0]).queryByRole("button", { name: /Switch/ }),
    ).not.toBeInTheDocument();
    expect(
      within(rows[1]).getByText("Admin · 1 member · US"),
    ).toBeInTheDocument();
    expect(
      within(rows[1]).getByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    ).toBeInTheDocument();
  });

  // happy-dom has no layout, so this pins the CSS contract: the panel is capped
  // at the space Radix measures, and only the list scrolls under the search.
  test("a long list scrolls inside a panel capped to the viewport", async () => {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    const rows = await screen.findAllByRole("listitem");
    const scroller = rows[0].parentElement as HTMLElement;
    expect(scroller).toHaveClass("ui:overflow-y-auto", "ui:min-h-0");
    expect(
      scroller.closest("[data-radix-popper-content-wrapper] > *"),
    ).toHaveClass("ui:max-h-(--radix-popover-content-available-height)");
  });

  test("a member reads Member (O04)", async () => {
    list.mockResolvedValue([{ ...zipstack, role: "user" }, personal]);
    await open();
    expect(
      await screen.findByText("Member · 40 members · US"),
    ).toBeInTheDocument();
  });

  test("one organisation: nothing to switch to (O03)", async () => {
    list.mockResolvedValue([zipstack]);
    await open();
    expect(
      await screen.findByText(/^you belong to 1 organisation$/i),
    ).toBeInTheDocument();
    expect(screen.getByText("Nothing to switch to.")).toBeInTheDocument();
  });

  test("search narrows the rows by name", async () => {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    await screen.findByText("Tanushree’s organisation");
    await userEvent.type(
      screen.getByRole("searchbox", { name: "Find an organisation" }),
      "tanu",
    );
    expect(
      screen.queryByText("Zipstack", { selector: "li *" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Tanushree’s organisation")).toBeInTheDocument();
  });

  test("a failed load shows the error with retry; the pill keeps its name", async () => {
    list
      .mockRejectedValueOnce(new Error("HTTP 500"))
      .mockResolvedValueOnce([zipstack, personal]);
    await open();
    expect(
      await screen.findByText("Could not load your organisations."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Organisation: Zipstack/ }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("Tanushree’s organisation"),
    ).toBeInTheDocument();
  });

  test("switching asks first (O02), then lands on the same section in the new organisation", async () => {
    list.mockResolvedValue([zipstack, personal]);
    switchTo.mockResolvedValue();
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    const dialog = screen.getByRole("alertdialog");
    // The Unstract theme's sidebar is navy under dark text.
    expect(dialog).toHaveClass("ui:bg-popover");
    expect(
      within(dialog).getByText("Switch to Tanushree’s organisation?"),
    ).toBeInTheDocument();
    expect(switchTo).not.toHaveBeenCalled();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Switch organisation" }),
    );
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith("/tanushree/tools"),
    );
    expect(switchTo).toHaveBeenCalledWith("org_td");
  });

  test("switching on an LLMWhisperer page stays in LLMWhisperer", async () => {
    vi.stubGlobal("location", {
      ...window.location,
      pathname: "/llm-whisperer/zipstack/playground",
      assign,
    });
    list.mockResolvedValue([zipstack, personal]);
    switchTo.mockResolvedValue();
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    await userEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "Switch organisation",
      }),
    );
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(
        "/llm-whisperer/tanushree/playground",
      ),
    );
  });

  test("when the identity provider picks the organisation, switching signs in again naming it", async () => {
    list.mockResolvedValue([zipstack, personal]);
    await open({ ...current, switchViaLogin: true });
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Switch organisation" }),
    );
    expect(assign).toHaveBeenCalledWith(
      "/api/v1/login?organization=org_td&prompt=none",
    );
    expect(switchTo).not.toHaveBeenCalled();
  });

  test("cancel switches nothing", async () => {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(switchTo).not.toHaveBeenCalled();
    expect(assign).not.toHaveBeenCalled();
  });

  // The Switch button that opened the dialog unmounted with the popover.
  test.each([
    [
      "Cancel",
      () => userEvent.click(screen.getByRole("button", { name: "Cancel" })),
    ],
    ["Escape", () => userEvent.keyboard("{Escape}")],
  ])("closing the confirm dialog with %s puts focus back on the pill", async (_, close) => {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    await close();
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: /Organisation: Zipstack/ }),
    );
  });

  test("a 403 says access was removed, disables the switch and reloads the list", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    // The reload never settles, so the list stays empty behind the dialog.
    list
      .mockResolvedValueOnce([zipstack, personal])
      .mockReturnValueOnce(new Promise(() => undefined));
    switchTo.mockRejectedValue(new OrganizationError("access-removed"));
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    const dialog = screen.getByRole("alertdialog");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Switch organisation" }),
    );
    expect(
      await within(dialog).findByText(
        "You no longer have access to Tanushree’s organisation.",
      ),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByRole("button", { name: "Switch organisation" }),
    ).toBeDisabled();
    expect(list).toHaveBeenCalledTimes(2);
    // The current organisation keeps its details while the list reloads.
    expect(within(dialog).getByText("Admin · 40 members")).toBeInTheDocument();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  test("a failed load shows the failed request's id", async () => {
    list.mockRejectedValue(
      new ApiError({ kind: "server", message: "Boom", requestId: "req-7" }),
    );
    await open();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load your organisations.");
    expect(alert).toHaveTextContent("Request ID req-7");
  });

  test("a refused switch shows the refused request's id", async () => {
    list.mockResolvedValue([zipstack, personal]);
    switchTo.mockRejectedValue(
      new OrganizationError(
        "access-removed",
        {},
        new ApiError({ kind: "forbidden", message: "No", requestId: "req-8" }),
      ),
    );
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Switch organisation" }),
    );
    expect(await screen.findByText("Request ID")).toBeInTheDocument();
    expect(screen.getByText("req-8")).toBeInTheDocument();
  });

  test("a failed switch says so and stays put", async () => {
    list.mockResolvedValue([zipstack, personal]);
    switchTo.mockRejectedValue(new Error("HTTP 403"));
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Switch organisation" }),
    );
    expect(
      await screen.findByText("Could not switch. Try again."),
    ).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  async function openConfirm() {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    return screen.getByRole("alertdialog");
  }

  test("while the switch is in flight Cancel and Escape keep the dialog open", async () => {
    let finish: () => void = () => undefined;
    switchTo.mockReturnValue(
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
    );
    const dialog = await openConfirm();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Switch organisation" }),
    );
    expect(
      within(dialog).getByRole("button", { name: "Cancel" }),
    ).toBeDisabled();
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    finish();
    await waitFor(() => expect(assign).toHaveBeenCalledTimes(1));
  });

  test("a 500 offers a retry and enables the confirm button again", async () => {
    switchTo.mockRejectedValue(new Error("HTTP 500"));
    const dialog = await openConfirm();
    const confirm = within(dialog).getByRole("button", {
      name: "Switch organisation",
    });
    await userEvent.click(confirm);
    await screen.findByText("Could not switch. Try again.");
    expect(confirm).toBeEnabled();
    expect(
      within(dialog).getByRole("button", { name: "Cancel" }),
    ).toBeEnabled();
  });

  const expired = () =>
    new ApiError({ kind: "unauthenticated", message: "m", status: 401 });

  test("a 401 on the list shows no error while the page leaves for sign-in", async () => {
    list.mockRejectedValue(expired());
    await open();
    await waitFor(() => expect(list).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(
      screen.queryByText("Could not load your organisations."),
    ).not.toBeInTheDocument();
  });

  test("a 401 on switch shows no retry while the page leaves for sign-in", async () => {
    switchTo.mockRejectedValue(expired());
    const dialog = await openConfirm();
    const confirm = within(dialog).getByRole("button", {
      name: "Switch organisation",
    });
    await userEvent.click(confirm);
    await waitFor(() => expect(switchTo).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(
      screen.queryByText("Could not switch. Try again."),
    ).not.toBeInTheDocument();
    expect(confirm).toBeDisabled();
  });

  test("a 412 with a known cause goes to the error page that explains it", async () => {
    list.mockRejectedValue(
      new OrganizationError("session-ended", {
        code: "INS",
        domain: "acme.com",
      }),
    );
    await open();
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith("/error?code=INS&domain=acme.com"),
    );
  });

  test("a 412 with an empty body means the session is gone: go to sign-in", async () => {
    list.mockRejectedValue(new OrganizationError("session-ended"));
    await open();
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/landing"));
    expect(
      screen.queryByText("Could not load your organisations."),
    ).not.toBeInTheDocument();
  });

  test("a search with no match says so instead of an empty list", async () => {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    await screen.findByText("Tanushree’s organisation");
    await userEvent.type(
      screen.getByRole("searchbox", { name: "Find an organisation" }),
      "zzz",
    );
    expect(screen.getByText("No organisations match")).toBeInTheDocument();
    expect(screen.queryByText(/you belong to/i)).not.toBeInTheDocument();
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
  });

  test("the current organisation missing from a list of one other: a Switch row, no 'Nothing to switch to.'", async () => {
    list.mockResolvedValue([personal]);
    await open();
    expect(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Nothing to switch to.")).not.toBeInTheDocument();
    expect(
      screen.getByText(/^you belong to 2 organisations$/i),
    ).toBeInTheDocument();
  });

  test("an empty list with no query: nothing to switch to, no 'No organisations match'", async () => {
    list.mockResolvedValue([]);
    await open();
    expect(
      await screen.findByText("Nothing to switch to."),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("No organisations match"),
    ).not.toBeInTheDocument();
  });

  test("a reply that fails the shape check shows the load error with retry", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    list.mockRejectedValue(
      new Error("Organization list reply carried no organizations"),
    );
    await open();
    expect(
      await screen.findByText("Could not load your organisations."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  test("the confirm dialog takes the from side from the current organisation, listed or not", async () => {
    list.mockResolvedValue([personal]);
    switchTo.mockResolvedValue();
    await open();
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Switch to Tanushree’s organisation",
      }),
    );
    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByText("Zipstack")).toBeInTheDocument();
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Switch organisation" }),
    );
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith("/tanushree/tools"),
    );
  });

  test("marks the current row", async () => {
    list.mockResolvedValueOnce([zipstack, personal]);
    await open();
    await screen.findByText("Tanushree’s organisation");
    const rows = screen.getAllByRole("listitem");
    expect(rows[0]).toHaveAttribute("aria-current", "true");
    expect(rows[1]).not.toHaveAttribute("aria-current");
  });

  test("loading shows a skeleton announced as a status", async () => {
    list.mockReturnValue(new Promise(() => undefined));
    await open();
    const status = await screen.findByRole("status");
    expect(status).toHaveAttribute("data-slot", "skeleton");
    expect(status).toHaveTextContent("Loading organisations");
  });

  test("ignores a list response that is not from the latest request", async () => {
    let first: (orgs: Organization[]) => void = () => undefined;
    list
      .mockReturnValueOnce(
        new Promise<Organization[]>((resolve) => {
          first = resolve;
        }),
      )
      .mockResolvedValueOnce([zipstack, personal]);
    await open();
    await userEvent.keyboard("{Escape}");
    await userEvent.click(
      screen.getByRole("button", { name: /Organisation: Zipstack/ }),
    );
    expect(await screen.findByText(/^you belong to 2/i)).toBeInTheDocument();
    first([zipstack]);
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.getByText(/^you belong to 2/i)).toBeInTheDocument();
  });

  test("avatars show two letters for a one-word name, the pill one", async () => {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    await screen.findByText("Tanushree’s organisation");
    const rows = screen.getAllByRole("listitem");
    expect(within(rows[0]).getByText("ZI")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Organisation: Zipstack/ }),
    ).toHaveTextContent(/^Z/);
  });

  test("the Switch button carries the arrows icon", async () => {
    list.mockResolvedValue([zipstack, personal]);
    await open();
    const button = await screen.findByRole("button", {
      name: "Switch to Tanushree’s organisation",
    });
    expect(button.querySelector("svg.lucide-arrow-right-left")).not.toBeNull();
  });
});
