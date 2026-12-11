import { act, fireEvent, screen, within } from "@testing-library/react";
import { DataTable, type DataTableColumn } from "@v1/components/ui/data-table";
import { renderV1 } from "@v1/test";
import type { JSX } from "react";
import {
  type NavigateFunction,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ListToolbar } from "./ListToolbar";
import {
  DEPLOYMENT_LIST,
  DeploymentListWithTable,
} from "./list-toolbar.gallery";
import type { ListCounts } from "./types";
import { DEFAULT_PAGE_SIZES, defineListState } from "./url";
import { SEARCH_DEBOUNCE_MS, useListState } from "./useListState";

type Filters = NonNullable<typeof DEPLOYMENT_LIST.filters>;

const OWNERS = [
  { value: "deepak", label: "Deepak" },
  { value: "ritwik", label: "Ritwik" },
];

function Location(): JSX.Element {
  const { search } = useLocation();
  return <output data-testid="url">{search}</output>;
}

function Toolbar({
  counts,
}: Readonly<{ counts?: ListCounts<Filters> }>): JSX.Element {
  const list = useListState(DEPLOYMENT_LIST);
  return (
    <>
      <ListToolbar
        list={list}
        label="API deployments"
        options={{ owner: OWNERS }}
        counts={counts}
      />
      <Location />
    </>
  );
}

function setup(route = "/", counts?: ListCounts<Filters>) {
  const harness = renderV1(<Toolbar counts={counts} />, { route });
  return harness;
}

const url = () => screen.getByTestId("url").textContent;
const chip = (name: RegExp) => screen.getByRole("button", { name });
const focusedName = () =>
  document.activeElement?.getAttribute("aria-label") ??
  document.activeElement?.textContent;

afterEach(() => {
  vi.useRealTimers();
});

describe("ListToolbar", () => {
  const QUEUES = defineListState({
    filters: {
      queue: {
        label: "Queue",
        options: [
          { value: "open", label: "Open" },
          { value: "closed", label: "Closed" },
        ],
        defaultValue: ["open"],
      },
    },
  });
  function Queues(): JSX.Element {
    const list = useListState(QUEUES);
    return (
      <>
        <ListToolbar list={list} label="queues" />
        <Location />
      </>
    );
  }

  it("restores the controls from a pasted URL", () => {
    setup("/?q=masa&status=success&status=error&owner=ritwik&sort=name");
    expect(
      screen.getByRole("searchbox", { name: "Search API deployments" }),
    ).toHaveValue("masa");
    // The chip shows the first value and counts the rest; its name lists every value.
    expect(chip(/^Status/)).toHaveAccessibleName("Status: Success, Error");
    expect(chip(/^Status/)).toHaveAttribute("data-active", "true");
    expect(chip(/^Owner/)).toHaveAccessibleName("Owner: Ritwik");
    expect(chip(/^Last run/)).toHaveAccessibleName("Last run: Any time");
    expect(chip(/^Last run/)).not.toHaveAttribute("data-active");
    expect(chip(/^Sort/)).toHaveAccessibleName("Sort: Name, ascending");
  });

  it("names the toolbar as a search landmark", () => {
    setup();
    expect(
      screen.getByRole("search", { name: "Search and filter API deployments" }),
    ).toBeInTheDocument();
  });

  it("ticks several values from the keyboard, keeping the menu open", async () => {
    const { user } = setup();
    chip(/^Status/).focus();
    await user.keyboard("{Enter}");
    const menu = screen.getByRole("menu");
    expect(focusedName()).toBe("All statuses");
    await user.keyboard("{ArrowDown}{ }");
    expect(url()).toBe("?status=success");
    await user.keyboard("{ArrowDown}{ }");
    expect(url()).toBe("?status=success&status=error");
    expect(menu).toBeInTheDocument();
    expect(
      within(menu).getByRole("menuitemcheckbox", { name: "Success" }),
    ).toHaveAttribute("aria-checked", "true");
    // Unticking keeps the other value.
    await user.keyboard("{ArrowUp}{ }");
    expect(url()).toBe("?status=error");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(chip(/^Status/));
  });

  it("clears a facet from its All row", async () => {
    const { user } = setup("/?status=error&status=success");
    await user.click(chip(/^Status/));
    await user.click(
      screen.getByRole("menuitemcheckbox", { name: "All statuses" }),
    );
    expect(url()).toBe("");
    expect(
      screen.getByRole("menuitemcheckbox", { name: "All statuses" }),
    ).toHaveAttribute("aria-checked", "true");
  });

  it("picks one value of a single-value facet and closes the menu", async () => {
    const { user } = setup();
    await user.click(chip(/^Owner/));
    const menu = screen.getByRole("menu");
    expect(
      within(menu)
        .getAllByRole("menuitemradio")
        .map((r) => r.textContent),
    ).toEqual(["Anyone", "Deepak", "Ritwik"]);
    await user.click(
      within(menu).getByRole("menuitemradio", { name: "Ritwik" }),
    );
    expect(url()).toBe("?owner=ritwik");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    await user.click(chip(/^Owner/));
    await user.click(screen.getByRole("menuitemradio", { name: "Anyone" }));
    expect(url()).toBe("");
  });

  it("shows counts beside each value and on the All row", async () => {
    const { user } = setup("/", {
      state: "ready",
      facets: { status: { total: 1333, values: { success: 318, error: 1 } } },
    });
    await user.click(chip(/^Status/));
    expect(
      screen.getByRole("menuitemcheckbox", { name: "All statuses 1,333" }),
    ).toBeVisible();
    expect(
      screen.getByRole("menuitemcheckbox", { name: "Success 318" }),
    ).toBeVisible();
    // A value the page has no count for shows none.
    expect(
      screen.getByRole("menuitemcheckbox", { name: "Never run" }),
    ).toBeVisible();
    await user.keyboard("{Escape}");
    await user.click(chip(/^Owner/));
    expect(screen.getByRole("menuitemradio", { name: "Deepak" })).toBeVisible();
  });

  it("shows no count for a value named after an Object.prototype key", async () => {
    function Owners(): JSX.Element {
      const list = useListState(DEPLOYMENT_LIST);
      return (
        <ListToolbar
          list={list}
          label="API deployments"
          options={{ owner: [{ value: "constructor", label: "Constructor" }] }}
          counts={{
            state: "ready",
            facets: { owner: { total: 3, values: {} } },
          }}
        />
      );
    }
    const { user } = renderV1(<Owners />);
    await user.click(chip(/^Owner/));
    expect(
      screen.getByRole("menuitemradio", { name: "Constructor" }),
    ).toBeVisible();
    expect(screen.queryByText("NaN")).not.toBeInTheDocument();
  });

  it("shows placeholders while counts load, and a note when they are unavailable", async () => {
    const loading = setup("/", { state: "loading" });
    await loading.user.click(chip(/^Status/));
    expect(screen.getByRole("menu")).toHaveAttribute("aria-busy", "true");
    expect(
      screen.getByRole("menuitemcheckbox", { name: "Success" }),
    ).toBeVisible();
    expect(
      screen.getByRole("menu").querySelectorAll('[data-slot="skeleton-block"]'),
    ).toHaveLength(5);
    loading.unmount();

    const unavailable = setup("/", { state: "unavailable" });
    await unavailable.user.click(chip(/^Status/));
    expect(screen.getByText("Counts unavailable")).toBeVisible();
    expect(screen.getByRole("menu")).not.toHaveAttribute("aria-busy");
    await unavailable.user.click(
      screen.getByRole("menuitemcheckbox", { name: "Error" }),
    );
    expect(url()).toBe("?status=error");
  });

  it("toggles a quick filter, which the Status chip reflects", async () => {
    const { user } = setup();
    const quick = screen.getByRole("button", { name: "Failing only" });
    expect(quick).toHaveAttribute("aria-pressed", "false");
    await user.click(quick);
    expect(url()).toBe("?status=error");
    expect(quick).toHaveAttribute("aria-pressed", "true");
    expect(chip(/^Status/)).toHaveAccessibleName("Status: Error");
    await user.click(quick);
    expect(url()).toBe("");
    expect(quick).toHaveAttribute("aria-pressed", "false");
  });

  it("debounces typing into the URL, and Enter puts it there at once", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { user } = setup();
    const search = screen.getByRole("searchbox");
    await user.type(search, "masa");
    expect(url()).toBe("");
    act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS));
    expect(url()).toBe("?q=masa");
    await user.type(search, "_cms{Enter}");
    expect(url()).toBe("?q=masa_cms");
  });

  it("leaves the search waiting on an Enter that confirms an IME candidate", () => {
    vi.useFakeTimers();
    setup();
    const search = screen.getByRole("searchbox");
    fireEvent.change(search, { target: { value: "にほん" } });
    fireEvent.keyDown(search, { key: "Enter", isComposing: true });
    fireEvent.keyDown(search, { key: "Enter", keyCode: 229 });
    expect(url()).toBe("");
    fireEvent.keyDown(search, { key: "Enter" });
    expect(url()).toBe(`?${new URLSearchParams({ q: "にほん" })}`);
  });

  it("lists every active value with a remove button, and moves focus on removal", async () => {
    const { user } = setup("/?q=masa&status=success&status=error&owner=ritwik");
    const summary = screen.getByRole("group", { name: "Active filters" });
    expect(
      within(summary)
        .getAllByRole("button")
        .map((b) => b.getAttribute("aria-label") ?? b.textContent),
    ).toEqual([
      "Remove Search: masa",
      "Remove Status: Success",
      "Remove Status: Error",
      "Remove Owner: Ritwik",
      "Clear filters",
    ]);
    await user.click(
      within(summary).getByRole("button", { name: "Remove Status: Success" }),
    );
    expect(url()).toBe("?q=masa&status=error&owner=ritwik");
    // Focus goes to the chip that took its place.
    expect(focusedName()).toBe("Remove Status: Error");
    await user.click(
      within(summary).getByRole("button", { name: "Remove Search: masa" }),
    );
    expect(url()).toBe("?status=error&owner=ritwik");
    expect(screen.getByRole("searchbox")).toHaveValue("");
    await user.click(
      screen.getByRole("button", { name: "Remove Owner: Ritwik" }),
    );
    expect(focusedName()).toBe("Remove Status: Error");
    await user.keyboard("{Enter}");
    // The last one gone, the summary goes and focus returns to the search box.
    expect(
      screen.queryByRole("group", { name: "Active filters" }),
    ).not.toBeInTheDocument();
    expect(document.activeElement).toBe(screen.getByRole("searchbox"));
    expect(url()).toBe("");
  });

  it("shows no summary at rest", () => {
    setup("/?sort=name&page=2");
    expect(
      screen.queryByRole("group", { name: "Active filters" }),
    ).not.toBeInTheDocument();
  });

  it("clears search and filters, keeps the sort, and focuses the search box", async () => {
    const { user } = setup("/?q=masa&status=error&lastRun=7d&sort=name&id=9");
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(url()).toBe("?id=9&sort=name");
    expect(screen.getByRole("searchbox")).toHaveValue("");
    expect(document.activeElement).toBe(screen.getByRole("searchbox"));
    expect(chip(/^Status/)).toHaveAccessibleName("Status: All statuses");
  });

  it("sorts from the menu: field, then direction", async () => {
    const { user } = setup();
    expect(chip(/^Sort/)).toHaveAccessibleName("Sort: Last run, descending");
    await user.click(chip(/^Sort/));
    await user.click(screen.getByRole("menuitemradio", { name: "Name" }));
    expect(url()).toBe("?sort=name");
    await user.click(chip(/^Sort/));
    expect(
      screen.getByRole("menuitemradio", { name: "Ascending" }),
    ).toHaveAttribute("aria-checked", "true");
    await user.click(screen.getByRole("menuitemradio", { name: "Descending" }));
    expect(url()).toBe("?sort=-name");
    // Picking the same field keeps its direction.
    await user.click(chip(/^Sort/));
    await user.click(screen.getByRole("menuitemradio", { name: "Name" }));
    expect(url()).toBe("?sort=-name");
  });

  it("shows no sort, with the direction rows disabled, when the list is unsorted", async () => {
    const { user } = setup("/?sort=");
    expect(chip(/^Sort/)).toHaveAccessibleName("Sort: None");
    await user.click(chip(/^Sort/));
    expect(
      screen.getByRole("menuitemradio", { name: "Ascending" }),
    ).toHaveAttribute("aria-disabled", "true");
  });

  it("renders only a search box for a list without facets or sorts, and its slots", () => {
    const SEARCH_ONLY = defineListState({});
    function SearchOnly(): JSX.Element {
      const list = useListState(SEARCH_ONLY);
      return (
        <ListToolbar
          list={list}
          label="workflows"
          actions={<button type="button">Refresh</button>}
          dateRange={<button type="button">Last 24 hours</button>}
        />
      );
    }
    renderV1(<SearchOnly />);
    const toolbar = screen.getByRole("search");
    expect(within(toolbar).getByRole("searchbox")).toHaveAttribute(
      "placeholder",
      "Search workflows",
    );
    expect(
      within(toolbar)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Last 24 hours", "Refresh"]);
  });

  it("offers All on a facet whose default narrows, and restores the default from the summary", async () => {
    const { user } = renderV1(<Queues />);
    expect(chip(/^Queue/)).toHaveAccessibleName("Queue: Open");
    await user.click(chip(/^Queue/));
    await user.click(screen.getByRole("menuitemradio", { name: "All" }));
    expect(url()).toBe("?queue=");
    await user.click(screen.getByRole("button", { name: "Remove Queue: All" }));
    expect(url()).toBe("");
  });

  it("restores the default, not All, when the summary removes a facet's last value", async () => {
    const { user } = renderV1(<Queues />, { route: "/?queue=closed" });
    await user.click(
      screen.getByRole("button", { name: "Remove Queue: Closed" }),
    );
    expect(url()).toBe("");
    expect(chip(/^Queue/)).toHaveAccessibleName("Queue: Open");
    expect(
      screen.queryByRole("group", { name: "Active filters" }),
    ).not.toBeInTheDocument();
  });

  it("keeps the other values when the summary removes one of several", async () => {
    const { user } = setup("/?status=success&status=error");
    await user.click(
      screen.getByRole("button", { name: "Remove Status: Success" }),
    );
    expect(url()).toBe("?status=error");
  });
});

const SERVER_COLUMNS: DataTableColumn<Readonly<{ id: string }>>[] = [
  { id: "name", header: "Name", sortKey: "id", cell: (d) => d.id },
  { id: "lastRun", header: "Last run", sortKey: "id", cell: (d) => d.id },
];
const SERVER_ROWS = [{ id: "a" }, { id: "b" }];

let navigateTo: NavigateFunction = () => undefined;

/** A server-paged table on the hook, as the README wires one; 100 rows over 4 pages. */
function ServerList({
  total = 100,
}: Readonly<{ total?: number }>): JSX.Element {
  const list = useListState(DEPLOYMENT_LIST);
  navigateTo = useNavigate();
  return (
    <>
      <DataTable
        label="API deployments"
        columns={SERVER_COLUMNS}
        rows={SERVER_ROWS}
        getRowId={(d) => d.id}
        getRowLabel={(d) => d.id}
        sort={list.state.sort}
        onSortChange={list.setSort}
        pagination={{
          mode: "server",
          page: list.state.page,
          pageSize: list.state.pageSize,
          total,
          onPageChange: list.setPage,
          onPageSizeChange: list.setPageSize,
        }}
        toolbar={<ListToolbar list={list} label="API deployments" />}
      />
      <Location />
    </>
  );
}

describe("ListToolbar with a server-paged DataTable", () => {
  it("goes back across a sort change to the page it was on, keeping Forward", async () => {
    const { user } = renderV1(<ServerList />, { route: "/?page=3" });
    await user.click(screen.getByRole("button", { name: "Name" }));
    expect(url()).toBe("?sort=name");
    act(() => navigateTo(-1));
    expect(url()).toBe("?page=3");
    expect(chip(/^Sort/)).toHaveAccessibleName("Sort: Last run, descending");
    act(() => navigateTo(1));
    expect(url()).toBe("?sort=name");
  });

  it("brings a pasted page past the end into range", () => {
    renderV1(<ServerList />, { route: "/?page=9" });
    // 100 rows at 25 a page: the last page is 4.
    expect(url()).toBe("?page=4");
  });

  it("offers the same default page sizes as the list accepts", () => {
    renderV1(<ServerList />);
    const sizes = within(
      screen.getByRole("combobox", { name: "Rows per page" }),
    )
      .getAllByRole("option")
      .map((o) => Number(o.textContent));
    // The table's default menu and the list's default pageSizes are separate
    // constants; a size in one but not the other would snap back when picked.
    expect(sizes).toEqual([...DEFAULT_PAGE_SIZES]);
  });

  it("corrects a page past the end in place, so Back leaves it", () => {
    renderV1(<ServerList />, { route: "/?page=2" });
    act(() => navigateTo("/?page=9"));
    expect(url()).toBe("?page=4");
    act(() => navigateTo(-1));
    expect(url()).toBe("?page=2");
  });

  it("corrects in place when the count arrives or shrinks under the page", () => {
    const { rerender } = renderV1(<ServerList total={0} />);
    act(() => navigateTo("/?page=9"));
    // No count yet: the page from the URL stays.
    expect(url()).toBe("?page=9");
    rerender(<ServerList total={100} />);
    expect(url()).toBe("?page=4");
    // Rows deleted: 50 rows make 2 pages.
    rerender(<ServerList total={50} />);
    expect(url()).toBe("?page=2");
    // One entry, corrected twice: Back goes to where the list was before.
    act(() => navigateTo(-1));
    expect(url()).toBe("");
  });

  it("keeps the corrected page when Back restores a sort", async () => {
    const { user } = renderV1(<ServerList />, { route: "/?sort=name&page=9" });
    expect(url()).toBe("?sort=name&page=4");
    await user.click(chip(/^Sort/));
    await user.click(screen.getByRole("menuitemradio", { name: "Total runs" }));
    act(() => navigateTo(-1));
    expect(url()).toBe("?sort=name&page=4");
  });

  it("goes to page 1 on a sort from the menu, in one history entry", async () => {
    const { user } = renderV1(<ServerList />, { route: "/?page=3" });
    await user.click(chip(/^Sort/));
    await user.click(screen.getByRole("menuitemradio", { name: "Name" }));
    expect(url()).toBe("?sort=name");
    act(() => navigateTo(-1));
    expect(url()).toBe("?page=3");
  });
});

describe("ListToolbar with the DataTable", () => {
  it("shares one sort between the header and the menu", async () => {
    const { user } = renderV1(
      <>
        <DeploymentListWithTable />
        <Location />
      </>,
    );
    await user.click(screen.getByRole("button", { name: "Name" }));
    expect(url()).toBe("?sort=name");
    expect(chip(/^Sort/)).toHaveAccessibleName("Sort: Name, ascending");
    await user.click(chip(/^Sort/));
    await user.click(screen.getByRole("menuitemradio", { name: "Descending" }));
    expect(screen.getByRole("columnheader", { name: /Name/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
  });

  it("filters the rows from the URL and shows no results through the table", async () => {
    const { user } = renderV1(<DeploymentListWithTable />, {
      route: "/?status=error",
    });
    expect(screen.getAllByRole("row")).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.getAllByRole("row")).toHaveLength(6);
    await user.click(chip(/^Owner/));
    await user.click(screen.getByRole("menuitemradio", { name: "Ritwik" }));
    await user.click(chip(/^Status/));
    await user.click(screen.getByRole("menuitemcheckbox", { name: "Success" }));
    await user.keyboard("{Escape}");
    expect(screen.getByText("No deployments match.")).toBeInTheDocument();
  });

  it("narrows the example's rows by last run, against its fixed today", () => {
    renderV1(<DeploymentListWithTable />, { route: "/?lastRun=24h" });
    // The header row and the one run on the fixed today.
    expect(screen.getAllByRole("row")).toHaveLength(2);
  });

  it("keeps runs from the last week and drops older and never-run rows", () => {
    renderV1(<DeploymentListWithTable />, { route: "/?lastRun=7d" });
    expect(screen.getAllByRole("row")).toHaveLength(4);
    expect(screen.queryByText("Never")).not.toBeInTheDocument();
  });
});
