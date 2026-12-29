import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { ConfirmHost } from "@v1/components/ui/dialog";
import { Toaster } from "@v1/components/ui/feedback";
import {
  defineListState,
  type ListStateConfig,
  useListState,
} from "@v1/components/ui/list-toolbar";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { ApiError } from "@v1/services/errors";
import { renderV1 } from "@v1/test";
import type { JSX, ReactElement, ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ResourceList } from "./ResourceList";
import {
  MOCK_LIST,
  MOCK_RESOURCE,
  type MockDeployment,
  MockResourceList,
  mockDeployments,
} from "./resource-list.gallery";
import type { ResourceListProps } from "./types";

// A modal sets pointer-events: none on <body>.
const OPTIONS = { userEventOptions: { pointerEventsCheck: 0 } } as const;

// Only Date is faked, so a confirm's answer guard (400 ms) can be passed at once.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
});
afterEach(() => {
  vi.useRealTimers();
});
const passGuard = () => vi.setSystemTime(Date.now() + 1000);

function Location(): JSX.Element {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output data-testid="location" data-key={location.key}>
        {location.search}
      </output>
      <button
        type="button"
        data-testid="browser-back"
        onClick={() => navigate(-1)}
      >
        Browser back
      </button>
    </>
  );
}
const locationKey = () => screen.getByTestId("location").dataset.key;
const search = () => screen.getByTestId("location").textContent;

function render(element: ReactElement, route = "/") {
  return renderV1(
    <>
      {element}
      <ConfirmHost />
      <Toaster />
      <Location />
    </>,
    { route, ...OPTIONS },
  );
}

const ROWS = mockDeployments(8);

/** The mock resource on the pattern with only what a test passes: one server page of ROWS. */
function BarePage({
  listConfig = MOCK_LIST,
  total = 900,
  ...props
}: Partial<ResourceListProps<MockDeployment>> &
  Readonly<{ listConfig?: ListStateConfig; total?: number }>): JSX.Element {
  const list = useListState(listConfig);
  return (
    <ResourceList
      {...MOCK_RESOURCE}
      list={list}
      data={{ status: "success", rows: ROWS, total, refetch: () => undefined }}
      paging={{ mode: "server" }}
      {...props}
    />
  );
}
const rowOf = (id: string) =>
  screen.getByTestId(`mock-deployment-list-row-${id}`);

async function openMenu(user: ReturnType<typeof render>["user"], id: string) {
  await user.click(screen.getByTestId(`mock-deployment-list-actions-${id}`));
  return screen.getByRole("menu");
}

const menuLabels = (menu: HTMLElement) =>
  within(menu)
    .getAllByRole("menuitem")
    .map((item) => item.textContent);

describe("states", () => {
  it("shows skeleton rows while loading", () => {
    render(<MockResourceList status="pending" />);
    expect(screen.getByText(/Loading API deployments/)).toBeInTheDocument();
    expect(screen.queryByTestId(STATE_TEST_IDS.empty)).toBeNull();
  });

  it("shows the page's empty copy with the create flow", async () => {
    const { user } = render(<MockResourceList rows={[]} />);
    const empty = screen.getByTestId(STATE_TEST_IDS.empty);
    expect(within(empty).getByRole("heading")).toHaveTextContent(
      "No API deployments yet",
    );
    await user.click(
      within(empty).getByRole("button", { name: "New API deployment" }),
    );
    expect(
      screen.getByRole("dialog", { name: "New API deployment" }),
    ).toBeInTheDocument();
  });

  it("shows no results while searching, and Clear search puts the list back", async () => {
    const { user } = render(<MockResourceList />, "/?q=rent%20roll");
    const none = screen.getByTestId(STATE_TEST_IDS.noResults);
    expect(none).toHaveTextContent("Nothing matches “rent roll”");
    expect(screen.queryByTestId(STATE_TEST_IDS.empty)).toBeNull();
    await user.click(
      within(none).getByRole("button", { name: "Clear search" }),
    );
    expect(search()).toBe("");
    expect(rowOf("dep-1")).toBeInTheDocument();
  });

  it("shows the error with Retry", async () => {
    const onRetry = vi.fn();
    const { user } = render(
      <MockResourceList status="error" onRetry={onRetry} />,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Could not load API deployments");
    expect(alert).toHaveTextContent("The server did not answer");
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("shows the read-only chrome over the no-permission state", () => {
    render(<MockResourceList access="none" />);
    expect(screen.getByTestId(STATE_TEST_IDS.noPermission)).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 1, name: "API deployments" }),
    ).toBeInTheDocument();
    // One page title: the access message sits under it.
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(
      screen.getByRole("heading", {
        level: 2,
        name: "You don't have access to this page",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
    expect(
      screen.queryByRole("button", { name: "New API deployment" }),
    ).toBeNull();
  });

  it("switches from loading to rows to empty as the data changes", () => {
    const { rerender } = render(<MockResourceList status="pending" />);
    expect(screen.queryByTestId("mock-deployment-list-row-dep-1")).toBeNull();
    rerender(
      <>
        <MockResourceList />
        <Location />
      </>,
    );
    expect(rowOf("dep-1")).toBeInTheDocument();
    rerender(
      <>
        <MockResourceList rows={[]} />
        <Location />
      </>,
    );
    expect(screen.getByTestId(STATE_TEST_IDS.empty)).toBeInTheDocument();
  });
});

describe("permissions remove actions, never disable them", () => {
  it("offers every action the owner may take, Delete last", async () => {
    const { user } = render(<MockResourceList />);
    expect(
      screen.getByRole("button", { name: "New API deployment" }),
    ).toBeInTheDocument();
    const menu = await openMenu(user, "dep-1");
    expect(menuLabels(menu)).toEqual([
      "View logs",
      "Edit deployment",
      "Delete API deployment",
    ]);
  });

  it("removes what a row's permission forbids", async () => {
    const { user } = render(<MockResourceList />);
    // dep-4 is not the user's: no Edit, no Delete.
    const menu = await openMenu(user, "dep-4");
    expect(menuLabels(menu)).toEqual(["View logs"]);
    expect(
      within(menu).queryByRole("menuitem", { name: /Edit|Delete/ }),
    ).toBeNull();
  });

  it("read-only keeps only actions that change nothing, and drops create and selection", async () => {
    const { user } = render(<MockResourceList access="read-only" />);
    expect(
      screen.queryByRole("button", { name: "New API deployment" }),
    ).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
    const menu = await openMenu(user, "dep-1");
    expect(menuLabels(menu)).toEqual(["View logs"]);
  });

  it("renders the page's context bar with the title and the create action", () => {
    function Bar({
      title,
      actions,
    }: Readonly<{ title: string; actions?: ReactNode }>): JSX.Element {
      return (
        <header data-testid="page-bar">
          {title}
          {actions}
        </header>
      );
    }
    render(<BarePage contextBar={Bar} create={{ dialog: () => null }} />);
    const bar = screen.getByTestId("page-bar");
    expect(bar).toHaveTextContent("API deployments");
    expect(
      within(bar).getByRole("button", { name: "New API deployment" }),
    ).toBeInTheDocument();
  });

  it("read-only drawer has no Delete and no empty footer", async () => {
    render(<MockResourceList access="read-only" />, "/?id=dep-1");
    const drawer = await screen.findByRole("dialog", {
      name: "health-monitoring API",
    });
    expect(within(drawer).queryByRole("button", { name: "Delete" })).toBeNull();
    expect(drawer.querySelector('[data-slot="overlay-footer"]')).toBeNull();
  });

  it("read-only empty state has no create action", () => {
    render(<MockResourceList rows={[]} access="read-only" />);
    const empty = screen.getByTestId(STATE_TEST_IDS.empty);
    expect(within(empty).queryByRole("button")).toBeNull();
  });

  it("offers no Delete in the drawer for a row the user may not delete", async () => {
    render(<MockResourceList />, "/?id=dep-4");
    const drawer = await screen.findByRole("dialog", {
      name: "masa_eob_extraction",
    });
    expect(within(drawer).queryByRole("button", { name: "Delete" })).toBeNull();
  });

  it("offers no Delete in the drawer of a read-only list", async () => {
    render(<MockResourceList access="read-only" />, "/?id=dep-1");
    const drawer = await screen.findByRole("dialog", {
      name: "health-monitoring API",
    });
    expect(within(drawer).queryByRole("button", { name: "Delete" })).toBeNull();
  });

  it("offers selection only when the list is not read-only", () => {
    const bulk = () => <span>bulk</span>;
    const { unmount } = render(<MockResourceList bulkActions={bulk} />);
    expect(screen.getAllByRole("checkbox").length).toBeGreaterThan(0);
    unmount();
    render(<MockResourceList access="read-only" bulkActions={bulk} />);
    expect(screen.queryByRole("checkbox")).toBeNull();
  });
});

describe("drawer", () => {
  it("opens from a row click and puts its id in the URL", async () => {
    const { user } = render(<MockResourceList />);
    await user.click(within(rowOf("dep-3")).getByText("masa_cms"));
    expect(search()).toBe("?id=dep-3");
    expect(
      await screen.findByRole("dialog", { name: "masa_cms" }),
    ).toBeInTheDocument();
  });

  it("deep-links by id, and closing drops the id", async () => {
    const { user } = render(<MockResourceList />, "/?page=1&id=dep-2");
    const drawer = await screen.findByRole("dialog", {
      name: "API Hub - Purchase Order API",
    });
    expect(drawer).toHaveTextContent("api_hub_purchase_order_api_workflow");
    await user.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(search()).toBe("?page=1");
  });

  it("says a deep-linked row was not found once the list has loaded", async () => {
    render(<MockResourceList />, "/?id=gone");
    const drawer = await screen.findByRole("dialog", {
      name: "API deployment",
    });
    expect(
      within(drawer).getByText("API deployment not found"),
    ).toBeInTheDocument();
  });

  it("waits for the list before deciding a row is missing", async () => {
    render(<MockResourceList status="pending" />, "/?id=dep-1");
    const drawer = await screen.findByRole("dialog", {
      name: "API deployment",
    });
    expect(
      within(drawer).getByTestId(STATE_TEST_IDS.loading),
    ).toBeInTheDocument();
  });

  it("says the list failed, with Retry, not that a deep-linked row is gone", async () => {
    const onRetry = vi.fn();
    const { user } = render(
      <MockResourceList status="error" onRetry={onRetry} />,
      "/?id=dep-1",
    );
    const drawer = await screen.findByRole("dialog", {
      name: "API deployment",
    });
    expect(within(drawer).queryByText("API deployment not found")).toBeNull();
    const alert = within(drawer).getByRole("alert");
    expect(alert).toHaveTextContent("Could not load API deployment");
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("loads a row that is not on the page through rowQuery", async () => {
    const far: MockDeployment = {
      ...ROWS[0],
      id: "dep-900",
      name: "far-away API",
    };
    render(
      <BarePage
        drawer={{
          title: (row) => row.name,
          content: (row) => row.workflow,
          rowQuery: (id) => ({
            queryKey: ["mock", id],
            queryFn: async () =>
              id === far.id ? far : Promise.reject(new Error("no")),
          }),
        }}
      />,
      "/?id=dep-900",
    );
    expect(
      await screen.findByRole("dialog", { name: "far-away API" }),
    ).toBeInTheDocument();
  });

  it("says a row rowQuery gets a 404 for was not found, with no Retry", async () => {
    render(
      <BarePage
        drawer={{
          title: (row) => row.name,
          content: (row) => row.workflow,
          rowQuery: (id) => ({
            queryKey: ["mock-404", id],
            queryFn: () =>
              Promise.reject(
                new ApiError({
                  kind: "not_found",
                  status: 404,
                  message: "Not found.",
                }),
              ),
            retry: false,
          }),
        }}
      />,
      "/?id=dep-gone",
    );
    const drawer = await screen.findByRole("dialog", {
      name: "API deployment",
    });
    expect(
      await within(drawer).findByText("API deployment not found"),
    ).toBeInTheDocument();
    expect(within(drawer).queryByRole("button", { name: /retry/i })).toBeNull();
  });

  it("closes the drawer on Back after a row click opened it", async () => {
    const { user } = render(<MockResourceList />);
    await user.click(within(rowOf("dep-3")).getByText("masa_cms"));
    await screen.findByRole("dialog", { name: "masa_cms" });
    await user.click(screen.getByTestId("browser-back"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(search()).toBe("");
  });

  it("leaves no extra history entry when the drawer closes", async () => {
    const { user } = render(<MockResourceList />);
    const before = locationKey();
    await user.click(within(rowOf("dep-3")).getByText("masa_cms"));
    const drawer = await screen.findByRole("dialog", { name: "masa_cms" });
    await user.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // Back over the drawer's own entry: the list's first entry again.
    expect(locationKey()).toBe(before);
  });

  it("closes a drawer it opened by going back once its row is deleted", async () => {
    const { user } = render(<MockResourceList />);
    const before = locationKey();
    await user.click(within(rowOf("dep-1")).getByText("health-monitoring API"));
    const drawer = await screen.findByRole("dialog", {
      name: "health-monitoring API",
    });
    await user.click(within(drawer).getByRole("button", { name: "Delete" }));
    const confirm = await screen.findByRole("alertdialog");
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
    await waitFor(() => expect(locationKey()).toBe(before));
    expect(search()).toBe("");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("leaves no way Back into a deep-linked drawer once it is closed", async () => {
    const { user } = render(<MockResourceList />, "/?q=masa&id=dep-3");
    const drawer = await screen.findByRole("dialog", { name: "masa_cms" });
    await user.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await user.click(screen.getByTestId("browser-back"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("pushes one entry when the same row is clicked twice", async () => {
    const { user } = render(<MockResourceList />);
    const before = locationKey();
    // Two clicks that both reach the row (a modal's outside dismiss listens
    // for pointerdown, which these do not send).
    const cell = within(rowOf("dep-3")).getByText("masa_cms");
    fireEvent.click(cell);
    fireEvent.click(cell);
    const drawer = await screen.findByRole("dialog", { name: "masa_cms" });
    await user.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(locationKey()).toBe(before);
  });

  it("keeps the page's rowQuery options, such as select", async () => {
    render(
      <BarePage
        drawer={{
          title: (row) => row.name,
          content: (row) => row.workflow,
          rowQuery: (id) => ({
            queryKey: ["mock-select", id],
            queryFn: async () => ({ ...ROWS[0], id, name: "raw" }),
            select: (row) => ({ ...row, name: "selected API" }),
          }),
        }}
      />,
      "/?id=dep-900",
    );
    expect(
      await screen.findByRole("dialog", { name: "selected API" }),
    ).toBeInTheDocument();
  });
});

describe("delete", () => {
  it("asks the destructive confirm, deletes, and closes the row's drawer", async () => {
    const onDelete = vi.fn();
    const { user } = render(
      <MockResourceList onDelete={onDelete} />,
      "/?id=dep-1",
    );
    const drawer = await screen.findByRole("dialog", {
      name: "health-monitoring API",
    });
    await user.click(within(drawer).getByRole("button", { name: "Delete" }));
    const confirm = await screen.findByRole("alertdialog", {
      name: "Delete “health-monitoring API”?",
    });
    expect(confirm).toHaveTextContent(
      "Systems that post to its endpoint will get errors.",
    );
    expect(confirm).toHaveTextContent("This cannot be undone.");
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith("dep-1"));
    await waitFor(() => expect(search()).toBe(""));
    expect(
      await screen.findByText("Deleted “health-monitoring API”"),
    ).toBeInTheDocument();
  });

  it("does nothing when the confirm is cancelled", async () => {
    const onDelete = vi.fn();
    const { user } = render(<MockResourceList onDelete={onDelete} />);
    const menu = await openMenu(user, "dep-1");
    await user.click(
      within(menu).getByRole("menuitem", { name: "Delete API deployment" }),
    );
    const confirm = await screen.findByRole("alertdialog");
    passGuard();
    await user.click(within(confirm).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onDelete).not.toHaveBeenCalled();
  });

  it("shows the blocked confirm with the server's reason when the server refuses", async () => {
    const onDelete = vi.fn();
    const { user } = render(<MockResourceList onDelete={onDelete} />);
    // dep-3 is used by a pipeline: the server answers 409.
    const menu = await openMenu(user, "dep-3");
    await user.click(
      within(menu).getByRole("menuitem", { name: "Delete API deployment" }),
    );
    const confirm = await screen.findByRole("alertdialog", {
      name: "Delete “masa_cms”?",
    });
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
    const blocked = await screen.findByRole("alertdialog", {
      name: "“masa_cms” can't be deleted",
    });
    expect(blocked).toHaveTextContent(
      "A pipeline still uses this deployment. Remove it from the pipeline first.",
    );
    expect(
      within(blocked).queryByRole("button", { name: /Delete/ }),
    ).toBeNull();
    expect(onDelete).not.toHaveBeenCalled();
  });

  it("keeps the drawer open when the server refuses its delete", async () => {
    const onDelete = vi.fn();
    const { user } = render(
      <MockResourceList onDelete={onDelete} />,
      "/?id=dep-3",
    );
    const drawer = await screen.findByRole("dialog", { name: "masa_cms" });
    await user.click(within(drawer).getByRole("button", { name: "Delete" }));
    const confirm = await screen.findByRole("alertdialog", {
      name: "Delete “masa_cms”?",
    });
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
    const blocked = await screen.findByRole("alertdialog", {
      name: "“masa_cms” can't be deleted",
    });
    passGuard();
    // The footer's Close, after the header's.
    const closes = within(blocked).getAllByRole("button", { name: "Close" });
    await user.click(closes[closes.length - 1]);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(
      screen.getByRole("dialog", { name: "masa_cms" }),
    ).toBeInTheDocument();
    expect(search()).toBe("?id=dep-3");
    expect(screen.queryByText(/Deleted “masa_cms”/)).toBeNull();
    expect(onDelete).not.toHaveBeenCalled();
  });

  it("does not go back again when Back closed the drawer during its delete", async () => {
    const resolvers: Array<() => void> = [];
    const pending = new Promise<void>((resolve) => {
      resolvers.push(resolve);
    });
    const finish = () => {
      for (const resolve of resolvers) {
        resolve();
      }
    };
    const { user } = render(<MockResourceList onDelete={() => pending} />);
    await user.click(screen.getByRole("button", { name: /^Name/ }));
    expect(search()).toBe("?sort=name");
    await user.click(within(rowOf("dep-1")).getByText("health-monitoring API"));
    const drawer = await screen.findByRole("dialog", {
      name: "health-monitoring API",
    });
    await user.click(within(drawer).getByRole("button", { name: "Delete" }));
    const confirm = await screen.findByRole("alertdialog");
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
    await user.click(screen.getByTestId("browser-back"));
    expect(search()).toBe("?sort=name");
    finish();
    await screen.findByText(/Deleted “health-monitoring API”/);
    expect(search()).toBe("?sort=name");
  });

  it("does not fetch the row its drawer is deleting", async () => {
    const far: MockDeployment = {
      ...ROWS[0],
      id: "dep-900",
      name: "far-away API",
    };
    const fetchRow = vi.fn(async (id: string) => {
      if (fetchRow.mock.calls.length > 1) {
        throw new ApiError({
          kind: "not_found",
          status: 404,
          message: "Not found.",
        });
      }
      return { ...far, id };
    });
    function Page(): JSX.Element {
      const queryClient = useQueryClient();
      return (
        <BarePage
          drawer={{
            title: (row) => row.name,
            content: (row) => row.workflow,
            actions: (_row, { remove }) =>
              remove ? (
                <button type="button" onClick={() => void remove()}>
                  Delete
                </button>
              ) : null,
            rowQuery: (id) => ({
              queryKey: ["mock", id],
              queryFn: () => fetchRow(id),
            }),
          }}
          remove={{
            confirm: () => ({ description: "Gone." }),
            run: async () => {
              await queryClient.invalidateQueries({ queryKey: ["mock"] });
            },
          }}
        />
      );
    }
    const { user } = render(<Page />, "/?id=dep-900");
    const drawer = await screen.findByRole("dialog", { name: "far-away API" });
    await user.click(within(drawer).getByRole("button", { name: "Delete" }));
    const confirm = await screen.findByRole("alertdialog");
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
    await waitFor(() => expect(search()).toBe(""));
    expect(fetchRow).toHaveBeenCalledOnce();
    expect(screen.queryByText("Not found.")).toBeNull();
  });
});

describe("client paging", () => {
  it("pages in the browser from the URL and never shows a row past its limit", () => {
    render(
      <MockResourceList rows={mockDeployments(40)} clientLimit={30} />,
      "/?page=3&pageSize=10",
    );
    expect(rowOf("dep-21")).toBeInTheDocument();
    expect(rowOf("dep-30")).toBeInTheDocument();
    expect(screen.queryByTestId("mock-deployment-list-row-dep-20")).toBeNull();
    expect(screen.queryByTestId("mock-deployment-list-row-dep-31")).toBeNull();
    // Three pages of ten: the limit, not the 40 the endpoint returned.
    expect(screen.getByLabelText("Page number, 1 to 3")).toBeInTheDocument();
  });

  it("acts in client mode only on selected rows the search shows", async () => {
    const bulk = ({ selectedIds }: { selectedIds: readonly string[] }) => (
      <output data-testid="bulk">{selectedIds.join(",")}</output>
    );
    function Search({ q }: Readonly<{ q: string }>): JSX.Element {
      return <Link to={q ? `/?q=${q}` : "/"}>{`search ${q || "none"}`}</Link>;
    }
    const { user } = render(
      <>
        <MockResourceList clientLimit={100} bulkActions={bulk} />
        <Search q="invoice" />
        <Search q="" />
      </>,
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Select health-monitoring API" }),
    );
    await user.click(screen.getByRole("link", { name: "search invoice" }));
    await user.click(
      await screen.findByRole("checkbox", { name: "Select invoice-parser" }),
    );
    expect(screen.getByTestId("bulk")).toHaveTextContent(/^dep-7$/);
    await user.click(screen.getByRole("link", { name: "search none" }));
    expect(await screen.findByTestId("bulk")).toHaveTextContent(
      /^dep-1,dep-7$/,
    );
  });

  it("starts the selection over in server mode when the search changes", async () => {
    const bulk = ({ selectedIds }: { selectedIds: readonly string[] }) => (
      <output data-testid="bulk">{selectedIds.join(",")}</output>
    );
    const { user } = render(
      <>
        <BarePage bulkActions={bulk} />
        <Link to="/?q=nothing-here">search</Link>
      </>,
    );
    const name = `Select ${ROWS[0].name}`;
    await user.click(screen.getByRole("checkbox", { name }));
    expect(screen.getByTestId("bulk")).toHaveTextContent(ROWS[0].id);
    await user.click(screen.getByRole("link", { name: "search" }));
    await waitFor(() => expect(screen.queryByTestId("bulk")).toBeNull());
    expect(screen.getByRole("checkbox", { name })).not.toBeChecked();
  });

  it("drops a deleted row from the selection", async () => {
    const bulk = ({ selectedIds }: { selectedIds: readonly string[] }) => (
      <output data-testid="bulk">{selectedIds.join(",")}</output>
    );
    const { user } = render(<MockResourceList bulkActions={bulk} />);
    await user.click(
      screen.getByRole("checkbox", { name: "Select health-monitoring API" }),
    );
    await user.click(screen.getByRole("checkbox", { name: "Select masa_cms" }));
    const menu = await openMenu(user, "dep-1");
    await user.click(
      within(menu).getByRole("menuitem", { name: "Delete API deployment" }),
    );
    const confirm = await screen.findByRole("alertdialog");
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("bulk")).toHaveTextContent(/^dep-3$/),
    );
  });

  it("gives client-mode bulk actions the selected rows of every page", async () => {
    const bulk = ({
      selectedRows,
    }: {
      selectedRows: readonly MockDeployment[];
    }) => (
      <output data-testid="bulk-rows">
        {selectedRows.map((row) => row.id).join(",")}
      </output>
    );
    const { user } = render(
      <MockResourceList
        rows={mockDeployments(20)}
        clientLimit={100}
        bulkActions={bulk}
      />,
      "/?pageSize=10",
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Select health-monitoring API" }),
    );
    await user.click(screen.getByRole("button", { name: /Next/ }));
    await user.click(
      await screen.findByRole("checkbox", {
        name: "Select masa_eob_extraction 2",
      }),
    );
    expect(screen.getByTestId("bulk-rows")).toHaveTextContent(/^dep-1,dep-11$/);
  });

  it("Clear selection also clears selected rows the search hides", async () => {
    const bulk = ({ selectedIds }: { selectedIds: readonly string[] }) => (
      <output data-testid="bulk">{selectedIds.join(",")}</output>
    );
    const { user } = render(
      <MockResourceList clientLimit={100} bulkActions={bulk} />,
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Select health-monitoring API" }),
    );
    await user.type(
      screen.getByRole("searchbox", { name: "Search API deployments" }),
      "invoice{Enter}",
    );
    await user.click(
      await screen.findByRole("checkbox", { name: "Select invoice-parser" }),
    );
    await user.click(screen.getByRole("button", { name: "Clear selection" }));
    await user.clear(
      screen.getByRole("searchbox", { name: "Search API deployments" }),
    );
    expect(search()).toBe("");
    expect(screen.queryByTestId("bulk")).toBeNull();
  });
});

describe("a server page past the end", () => {
  const notFound = () =>
    new ApiError({ kind: "not_found", status: 404, message: "Not found." });

  /** Records every "Could not load" alert that is ever rendered, however briefly. */
  function watchForErrors() {
    const seen: string[] = [];
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (node instanceof Element) {
            const alerts = [
              ...(node.matches('[role="alert"]') ? [node] : []),
              ...node.querySelectorAll('[role="alert"]'),
            ];
            seen.push(...alerts.map((a) => a.textContent ?? ""));
          }
        }
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });
    return {
      errors: () => seen.filter((text) => text.includes("Could not load")),
      stop: () => observer.disconnect(),
    };
  }

  /**
   * A page as the README asks for: the list query reads one server page from
   * a store, a 404 past the end; `run` deletes and invalidates the list.
   */
  function ServerPage({
    drawer,
    rowQuery,
  }: Readonly<{
    drawer?: boolean;
    rowQuery?: boolean;
  }>): JSX.Element {
    const queryClient = useQueryClient();
    const list = useListState(MOCK_LIST);
    const { page, pageSize } = list.state;
    const query = useQuery({
      queryKey: ["server-store", page, pageSize],
      queryFn: () => {
        const start = (page - 1) * pageSize;
        if (page > 1 && start >= store.length) {
          throw notFound();
        }
        return {
          results: store.slice(start, start + pageSize),
          count: store.length,
        };
      },
      retry: false,
    });
    return (
      <ResourceList
        {...MOCK_RESOURCE}
        list={list}
        paging={{ mode: "server" }}
        data={{
          status: query.status,
          rows: query.data?.results,
          total: query.data?.count,
          error: query.error?.message,
          cause: query.error,
          refetch: () => void query.refetch(),
        }}
        remove={{
          confirm: () => ({ description: "Gone for good." }),
          run: async (row) => {
            store = store.filter((held) => held.id !== row.id);
            await queryClient.invalidateQueries({ queryKey: ["server-store"] });
          },
        }}
        drawer={
          drawer
            ? {
                title: (row) => row.name,
                content: (row) => row.workflow,
                rowQuery: rowQuery
                  ? (id) => ({
                      queryKey: ["server-elsewhere", id],
                      queryFn: async () => ({
                        ...ROWS[1],
                        id,
                        name: "elsewhere API",
                      }),
                    })
                  : undefined,
                actions: (_row, { remove }) => (
                  <button type="button" onClick={() => void remove?.()}>
                    Delete
                  </button>
                ),
              }
            : undefined
        }
      />
    );
  }
  let store: MockDeployment[] = [];
  const fill = (count: number) => {
    store = mockDeployments(count).slice();
  };

  async function confirmDelete(user: ReturnType<typeof render>["user"]) {
    const confirm = await screen.findByRole("alertdialog");
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
  }

  it("steps back with no error when a delete that invalidates empties the last page", async () => {
    fill(21);
    const watch = watchForErrors();
    const { user } = render(<ServerPage />, "/?page=3&pageSize=10");
    const lastRow = store[20]?.id ?? "";
    await screen.findByTestId(`mock-deployment-list-row-${lastRow}`);
    const menu = await openMenu(user, lastRow);
    await user.click(
      within(menu).getByRole("menuitem", { name: "Delete API deployment" }),
    );
    await confirmDelete(user);
    await waitFor(() => expect(search()).toBe("?page=2&pageSize=10"));
    expect(
      await screen.findByTestId(`mock-deployment-list-row-${store[19]?.id}`),
    ).toBeInTheDocument();
    watch.stop();
    expect(watch.errors()).toEqual([]);
  });

  it("steps back when the row is deleted from its drawer, and the drawer closes", async () => {
    fill(11);
    const watch = watchForErrors();
    const { user } = render(<ServerPage drawer />, "/?page=2&pageSize=10");
    const name = store[10]?.name ?? "";
    await user.click(await screen.findByText(name));
    const drawer = await screen.findByRole("dialog", { name });
    await user.click(
      await within(drawer).findByRole("button", { name: "Delete" }),
    );
    await confirmDelete(user);
    await waitFor(() => expect(search()).toBe("?pageSize=10"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    watch.stop();
    expect(watch.errors()).toEqual([]);
  });

  it("stays on the page when a drawer opened by link deletes a row the page does not hold", async () => {
    fill(11);
    const { user } = render(
      <ServerPage drawer rowQuery />,
      "/?page=2&pageSize=10&id=dep-900",
    );
    const drawer = await screen.findByRole("dialog", { name: "elsewhere API" });
    await user.click(
      await within(drawer).findByRole("button", { name: "Delete" }),
    );
    await confirmDelete(user);
    expect(
      await screen.findByText("Deleted “elsewhere API”"),
    ).toBeInTheDocument();
    await waitFor(() => expect(search()).toBe("?page=2&pageSize=10"));
  });

  it("stays on the page when other rows remain on it", async () => {
    fill(12);
    const { user } = render(<ServerPage />, "/?page=2&pageSize=10");
    const kept = store[10]?.id ?? "";
    await screen.findByTestId(`mock-deployment-list-row-${kept}`);
    const menu = await openMenu(user, kept);
    await user.click(
      within(menu).getByRole("menuitem", { name: "Delete API deployment" }),
    );
    await confirmDelete(user);
    expect(await screen.findByText(/^Deleted “/)).toBeInTheDocument();
    expect(search()).toBe("?page=2&pageSize=10");
  });

  it("brings a pasted page past the end back to the first page, with no error", async () => {
    fill(5);
    const watch = watchForErrors();
    render(<ServerPage />, "/?page=99");
    await waitFor(() => expect(search()).toBe(""));
    expect(
      await screen.findByTestId(`mock-deployment-list-row-${store[0]?.id}`),
    ).toBeInTheDocument();
    watch.stop();
    expect(watch.errors()).toEqual([]);
  });

  it("shows the error for a 404 on page 1, and does not step", async () => {
    const list404 = (): JSX.Element => {
      const list = useListState(MOCK_LIST);
      return (
        <ResourceList
          {...MOCK_RESOURCE}
          list={list}
          paging={{ mode: "server" }}
          data={{
            status: "error",
            rows: undefined,
            error: "Not found.",
            cause: notFound(),
            refetch: () => undefined,
          }}
        />
      );
    };
    const Page = list404;
    render(<Page />, "/?pageSize=10");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Could not load API deployments",
    );
    expect(search()).toBe("?pageSize=10");
  });
});

describe("delete failures", () => {
  it("keeps any other failure in the confirm with its message", async () => {
    const { user } = render(
      <BarePage
        total={8}
        remove={{
          confirm: () => ({ description: "Gone for good." }),
          run: async () => {
            throw new ApiError({
              kind: "server",
              status: 500,
              message: "The database is down.",
            });
          },
        }}
      />,
    );
    const menu = await openMenu(user, "dep-1");
    await user.click(
      within(menu).getByRole("menuitem", { name: "Delete API deployment" }),
    );
    const confirm = await screen.findByRole("alertdialog");
    passGuard();
    await user.click(
      within(confirm).getByRole("button", { name: "Delete API deployment" }),
    );
    // The host words the alert (the app's shows the API message); the confirm stays open with it.
    expect(await within(confirm).findByRole("alert")).toBeInTheDocument();
    expect(
      screen.getByRole("alertdialog", {
        name: "Delete “health-monitoring API”?",
      }),
    ).toBe(confirm);
    expect(
      screen.queryByRole("alertdialog", { name: /can't be deleted/ }),
    ).toBeNull();
  });
});

describe("list state", () => {
  it("sorts through the URL", async () => {
    const { user } = render(<MockResourceList />);
    await user.click(screen.getByRole("button", { name: /Name/ }));
    expect(search()).toBe("?sort=name");
  });

  it("pages through the URL with server paging", async () => {
    const { user } = render(
      <MockResourceList rows={mockDeployments(30)} />,
      "/?pageSize=10",
    );
    await user.click(screen.getByRole("button", { name: /Next/ }));
    expect(search()).toBe("?page=2&pageSize=10");
    expect(rowOf("dep-11")).toBeInTheDocument();
    expect(screen.queryByTestId("mock-deployment-list-row-dep-1")).toBeNull();
  });

  it("searches, sorts and pages in the browser in client mode, and states its limit", () => {
    render(
      <MockResourceList rows={mockDeployments(40)} clientLimit={30} />,
      "/?q=masa&sort=-name",
    );
    const names = screen
      .getAllByTestId(/^mock-deployment-list-row-/)
      .map((row) => within(row).getAllByRole("cell")[1]?.textContent ?? "");
    // Every row that matches, the limit not reached, descending.
    expect(names.every((name) => name.includes("masa"))).toBe(true);
    expect(names).toHaveLength(12);
    expect(names).toEqual([...names].sort().reverse());
    expect(screen.queryByText(/Showing the first 30/)).toBeNull();
  });

  it("states the client limit, and finds a row past it by searching", async () => {
    const { user } = render(
      <MockResourceList rows={mockDeployments(40)} clientLimit={30} />,
    );
    expect(
      screen.getByText(/Showing the first 30 API deployments/),
    ).toBeInTheDocument();
    // dep-31, the 31st row, is "masa_cms 5".
    expect(screen.queryByTestId("mock-deployment-list-row-dep-31")).toBeNull();
    await user.type(
      screen.getByRole("searchbox", { name: "Search API deployments" }),
      "masa_cms 5{Enter}",
    );
    expect(rowOf("dep-31")).toBeInTheDocument();
    expect(screen.queryByText(/Showing the first 30/)).toBeNull();
  });

  it("brings a client page past the end into range in place", () => {
    render(
      <MockResourceList rows={mockDeployments(40)} clientLimit={30} />,
      "/?page=9&pageSize=10",
    );
    expect(search()).toBe("?page=3&pageSize=10");
    expect(rowOf("dep-21")).toBeInTheDocument();
  });
});

describe("list toolbar", () => {
  // `hidden`: an open drawer hides the page behind it from the tree.
  const searchBox = () =>
    screen.getByRole("searchbox", {
      name: "Search API deployments",
      hidden: true,
    });
  const chip = (name: RegExp) => screen.getByRole("button", { name });
  const shownIds = () =>
    screen
      .queryAllByTestId(/^mock-deployment-list-row-/)
      .map((row) =>
        row.dataset.testid?.replace("mock-deployment-list-row-", ""),
      );

  it("restores search, filter, sort and page from a pasted URL", () => {
    render(
      <MockResourceList rows={mockDeployments(40)} />,
      "/?q=masa&status=succeeded&sort=-name&page=2&pageSize=10",
    );
    expect(searchBox()).toHaveValue("masa");
    expect(chip(/^Status/)).toHaveAccessibleName("Status: Succeeded");
    expect(chip(/^Sort/)).toHaveAccessibleName("Sort: Name, descending");
    // 12 succeeding "masa" rows, name descending, ten a page: page 2 holds
    // the last two, "masa_cms 2" and "masa_cms".
    expect(shownIds()).toEqual(["dep-10", "dep-3"]);
    expect(screen.getByLabelText("Page number, 1 to 2")).toHaveValue("2");
    expect(screen.getByRole("combobox", { name: "Rows per page" })).toHaveValue(
      "10",
    );
    expect(search()).toBe(
      "?q=masa&status=succeeded&sort=-name&page=2&pageSize=10",
    );
  });

  it("narrows the list from the toolbar and goes back to page 1", async () => {
    const { user } = render(
      <MockResourceList rows={mockDeployments(40)} />,
      "/?page=2&pageSize=10",
    );
    await user.click(chip(/^Status/));
    await user.click(screen.getByRole("menuitemradio", { name: /Failed/ }));
    expect(search()).toBe("?status=failed&pageSize=10");
    // Every seventh row from the second is failing.
    expect(shownIds()).toEqual([
      "dep-2",
      "dep-9",
      "dep-16",
      "dep-23",
      "dep-30",
      "dep-37",
    ]);
  });

  it("commits a search on Enter, and Clear search empties the box", async () => {
    const { user } = render(<MockResourceList />);
    await user.type(searchBox(), "rent roll{Enter}");
    expect(search()).toBe("?q=rent+roll");
    const none = screen.getByTestId(STATE_TEST_IDS.noResults);
    await user.click(
      within(none).getByRole("button", { name: "Clear search" }),
    );
    expect(search()).toBe("");
    expect(searchBox()).toHaveValue("");
  });

  it("opens the drawer over a narrowed list, keeping its params, and Back closes it", async () => {
    const { user } = render(<MockResourceList />, "/?q=masa&status=succeeded");
    const before = locationKey();
    await user.click(within(rowOf("dep-3")).getByText("masa_cms"));
    expect(search()).toBe("?q=masa&status=succeeded&id=dep-3");
    await screen.findByRole("dialog", { name: "masa_cms" });
    // The drawer's id is not the list's: the toolbar keeps what it shows.
    expect(searchBox()).toHaveValue("masa");
    await user.click(screen.getByTestId("browser-back"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(search()).toBe("?q=masa&status=succeeded");
    expect(locationKey()).toBe(before);
    expect(searchBox()).toHaveValue("masa");
  });

  it("deep-links a drawer alongside the list's params, and closing keeps them", async () => {
    const { user } = render(
      <MockResourceList />,
      "/?q=masa&sort=-name&id=dep-4",
    );
    const drawer = await screen.findByRole("dialog", {
      name: "masa_eob_extraction",
    });
    expect(searchBox()).toHaveValue("masa");
    await user.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(search()).toBe("?q=masa&sort=-name");
    expect(chip(/^Sort/)).toHaveAccessibleName("Sort: Name, descending");
  });

  it("Back undoes a toolbar change, and the toolbar and rows follow", async () => {
    const { user } = render(<MockResourceList />, "/?status=failed");
    await user.click(chip(/^Status/));
    await user.click(screen.getByRole("menuitemradio", { name: /Succeeded/ }));
    expect(search()).toBe("?status=succeeded");
    await user.click(screen.getByTestId("browser-back"));
    expect(search()).toBe("?status=failed");
    expect(chip(/^Status/)).toHaveAccessibleName("Status: Failed");
    expect(shownIds()).toEqual(["dep-2"]);
  });

  it("offers the list's page sizes in the table", () => {
    const SIZED = defineListState({ pageSizes: [20, 40], defaultPageSize: 20 });
    render(<BarePage listConfig={SIZED} total={8} />);
    const sizes = within(
      screen.getByRole("combobox", { name: "Rows per page" }),
    )
      .getAllByRole("option")
      .map((option) => Number(option.textContent));
    expect(sizes).toEqual([20, 40]);
  });
});
