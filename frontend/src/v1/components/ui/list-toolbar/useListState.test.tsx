import { act } from "@testing-library/react";
import { renderHookV1 } from "@v1/test";
import { useLocation, useNavigate, useNavigationType } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineListState } from "./url";
import { SEARCH_DEBOUNCE_MS, useListState } from "./useListState";

const CONFIG = defineListState({
  filters: {
    status: {
      label: "Status",
      multiple: true,
      options: [
        { value: "success", label: "Success" },
        { value: "error", label: "Error" },
      ],
    },
    queue: {
      label: "Queue",
      options: [
        { value: "open", label: "Open" },
        { value: "closed", label: "Closed" },
      ],
      defaultValue: ["open"],
    },
  },
  quickFilters: {
    failing: { label: "Failing only", set: { status: ["error"] } },
  },
  sorts: [{ columnId: "name", label: "Name" }],
});

function setup(route = "/list") {
  return renderHookV1(
    () => ({
      list: useListState(CONFIG),
      location: useLocation(),
      navigationType: useNavigationType(),
      navigate: useNavigate(),
    }),
    { route, path: "/list" },
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("useListState", () => {
  it("restores every part of the state from a pasted URL", () => {
    const { result } = setup(
      "/list?q=masa&status=error&queue=closed&sort=-name&page=2&pageSize=50",
    );
    const { list } = result.current;
    expect(list.state).toEqual({
      search: "masa",
      filters: { status: ["error"], queue: ["closed"] },
      sort: { columnId: "name", direction: "desc" },
      page: 2,
      pageSize: 50,
    });
    expect(list.searchInput).toBe("masa");
    expect(list.isFiltered).toBe(true);
    expect(list.activeQuickFilters).toEqual(["failing"]);
  });

  it("is at rest with a clean URL", () => {
    const { result } = setup();
    expect(result.current.list.isFiltered).toBe(false);
    expect(result.current.list.activeQuickFilters).toEqual([]);
  });

  it("writes a filter to the URL as a new history entry, back on page 1", () => {
    const { result } = setup("/list?page=3&id=7");
    act(() => result.current.list.setFilter("status", ["error", "success"]));
    expect(result.current.location.search).toBe(
      "?id=7&status=success&status=error",
    );
    expect(result.current.navigationType).toBe("PUSH");
    expect(result.current.list.state.page).toBe(1);
  });

  it("does not navigate when nothing changes", () => {
    const { result } = setup("/list?status=error");
    const before = result.current.location.key;
    act(() => result.current.list.setFilter("status", ["error"]));
    expect(result.current.location.key).toBe(before);
  });

  it("composes two writes made before a render", () => {
    const { result } = setup();
    act(() => {
      result.current.list.setSort({ columnId: "name", direction: "asc" });
      result.current.list.setPage(1);
      result.current.list.setFilter("queue", ["closed"]);
    });
    expect(result.current.location.search).toBe("?queue=closed&sort=name");
  });

  it("waits for a pause in typing, then replaces the history entry", () => {
    vi.useFakeTimers();
    const { result } = setup("/list?page=2");
    act(() => result.current.list.setSearch("ma"));
    act(() => result.current.list.setSearch("masa"));
    expect(result.current.list.searchInput).toBe("masa");
    act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS - 1));
    expect(result.current.location.search).toBe("?page=2");
    act(() => vi.advanceTimersByTime(1));
    expect(result.current.location.search).toBe("?q=masa");
    expect(result.current.navigationType).toBe("REPLACE");
  });

  it("keeps typing that comes after a search reaches the URL", () => {
    vi.useFakeTimers();
    const { result } = setup();
    act(() => result.current.list.setSearch("ab"));
    act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS - 10));
    act(() => result.current.list.setSearch("abc"));
    act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS));
    expect(result.current.list.searchInput).toBe("abc");
    expect(result.current.list.state.search).toBe("abc");
  });

  it("puts the search in the URL at once on commit and when emptied", () => {
    vi.useFakeTimers();
    const { result } = setup();
    act(() => result.current.list.setSearch("inv"));
    act(() => result.current.list.commitSearch());
    expect(result.current.location.search).toBe("?q=inv");
    act(() => result.current.list.setSearch("  "));
    expect(result.current.location.search).toBe("");
    act(() => vi.runAllTimers());
    expect(result.current.location.search).toBe("");
  });

  it("follows a link to another search and drops a pending one", () => {
    vi.useFakeTimers();
    const { result } = setup("/list?q=first");
    act(() => result.current.list.setFilter("status", ["error"]));
    act(() => result.current.list.setSearch("second"));
    act(() => result.current.navigate("/list?q=elsewhere"));
    expect(result.current.list.searchInput).toBe("elsewhere");
    act(() => vi.runAllTimers());
    expect(result.current.list.state.search).toBe("elsewhere");
  });

  it("undoes filter, sort and page changes with Back, one step each, and redoes them with Forward", () => {
    const { result } = setup("/list?q=masa");
    act(() => result.current.list.setFilter("status", ["error"]));
    act(() =>
      result.current.list.setSort({ columnId: "name", direction: "desc" }),
    );
    act(() => result.current.list.setPage(2));
    expect(result.current.location.search).toBe(
      "?q=masa&status=error&sort=-name&page=2",
    );
    act(() => result.current.navigate(-1));
    expect(result.current.navigationType).toBe("POP");
    expect(result.current.location.search).toBe(
      "?q=masa&status=error&sort=-name",
    );
    act(() => result.current.navigate(-1));
    expect(result.current.location.search).toBe("?q=masa&status=error");
    act(() => result.current.navigate(-1));
    expect(result.current.list.state.filters.status).toEqual([]);
    expect(result.current.list.searchInput).toBe("masa");
    act(() => result.current.navigate(2));
    expect(result.current.location.search).toBe(
      "?q=masa&status=error&sort=-name",
    );
  });

  it("undoes a page size and the page Pagination picks with it in one Back", () => {
    const { result } = setup("/list?page=3");
    // Pagination's size change: the size, then the page that keeps the first
    // row in view, from one handler.
    act(() => {
      result.current.list.setPageSize(50);
      result.current.list.setPage(2);
    });
    expect(result.current.location.search).toBe("?page=2&pageSize=50");
    act(() => result.current.navigate(-1));
    expect(result.current.location.search).toBe("?page=3");
    act(() => result.current.navigate(1));
    expect(result.current.location.search).toBe("?page=2&pageSize=50");
  });

  it("keeps the first row in view on a page size change Pagination sends no page for", () => {
    const SIZED = defineListState({ pageSizes: [20, 25] });
    const { result } = renderHookV1(
      () => ({ list: useListState(SIZED), location: useLocation() }),
      { route: "/list?page=2", path: "/list" },
    );
    // Row 26 at 20 a page is still on page 2, so Pagination calls only
    // onPageSizeChange.
    act(() => result.current.list.setPageSize(20));
    expect(result.current.location.search).toBe("?page=2&pageSize=20");
    // Row 21 at 25 a page is on page 1.
    act(() => result.current.list.setPageSize(25));
    expect(result.current.location.search).toBe("");
  });

  it("still adds a history entry for a page change after a page size change", () => {
    const { result } = setup("/list");
    act(() => result.current.list.setPageSize(50));
    act(() => result.current.list.setPage(2));
    act(() => result.current.navigate(-1));
    expect(result.current.location.search).toBe("?pageSize=50");
  });

  it("adds a history entry for a page change after a page size that changed nothing", () => {
    const { result } = setup("/list?pageSize=50");
    act(() => {
      result.current.list.setPageSize(50);
      result.current.list.setPage(2);
    });
    expect(result.current.location.search).toBe("?page=2&pageSize=50");
    act(() => result.current.navigate(-1));
    expect(result.current.location.search).toBe("?pageSize=50");
  });

  it("ignores and warns about a sort on a column the list's sorts leave out", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const { result } = setup("/list?page=2");
    act(() =>
      result.current.list.setSort({ columnId: "owner", direction: "asc" }),
    );
    expect(result.current.location.search).toBe("?page=2");
    expect(result.current.list.state.sort).toBeNull();
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('"owner"'));
    // A listed column and clearing the sort still go through.
    act(() =>
      result.current.list.setSort({ columnId: "name", direction: "asc" }),
    );
    expect(result.current.location.search).toBe("?sort=name");
    act(() => result.current.list.setSort(null));
    expect(result.current.location.search).toBe("");
    expect(warn).toHaveBeenCalledTimes(1);
  });

  it("ignores and warns about a page size the list's pageSizes leave out", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const { result } = setup("/list?page=3");
    act(() => result.current.list.setPageSize(20));
    expect(result.current.location.search).toBe("?page=3");
    expect(result.current.list.state.pageSize).toBe(25);
    expect(warn).toHaveBeenCalledWith(expect.stringContaining("page size 20"));
    // Row 51 at 50 a page is on page 2.
    act(() => result.current.list.setPageSize(50));
    expect(result.current.location.search).toBe("?page=2&pageSize=50");
    expect(warn).toHaveBeenCalledTimes(1);
  });

  it("takes the sizes a list's pageSizes offer", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const SIZED = defineListState({ pageSizes: [20, 40], defaultPageSize: 20 });
    const { result } = renderHookV1(
      () => ({ list: useListState(SIZED), location: useLocation() }),
      { route: "/list", path: "/list" },
    );
    act(() => result.current.list.setPageSize(40));
    expect(result.current.location.search).toBe("?pageSize=40");
    act(() => result.current.list.setPageSize(25));
    expect(result.current.location.search).toBe("?pageSize=40");
    expect(warn).toHaveBeenCalledTimes(1);
  });

  it("sorts on any column when the list has no sorts", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const OPEN = defineListState({});
    const { result } = renderHookV1(
      () => ({ list: useListState(OPEN), location: useLocation() }),
      { route: "/list", path: "/list" },
    );
    act(() =>
      result.current.list.setSort({ columnId: "owner", direction: "desc" }),
    );
    expect(result.current.location.search).toBe("?sort=-owner");
    expect(warn).not.toHaveBeenCalled();
  });

  it("keeps a search still waiting when another writer changes only other parameters", () => {
    vi.useFakeTimers();
    const { result } = setup("/list?status=error");
    act(() => result.current.list.setSearch("masa"));
    // A row's drawer opens before the pause ends.
    act(() => result.current.navigate("/list?status=error&id=7"));
    expect(result.current.list.searchInput).toBe("masa");
    act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS));
    expect(result.current.list.state.search).toBe("masa");
    expect(result.current.location.search).toBe("?id=7&q=masa&status=error");
  });

  it("keeps a search still waiting when a second list on the page writes", () => {
    vi.useFakeTimers();
    const JOBS = defineListState({
      prefix: "jobs_",
      filters: CONFIG.filters,
    });
    const { result } = renderHookV1(
      () => ({
        list: useListState(CONFIG),
        jobs: useListState(JOBS),
        location: useLocation(),
      }),
      { route: "/list", path: "/list" },
    );
    act(() => result.current.list.setSearch("masa"));
    act(() => result.current.jobs.setFilter("status", ["error"]));
    expect(result.current.list.searchInput).toBe("masa");
    act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS));
    expect(result.current.location.search).toBe("?jobs_status=error&q=masa");
  });

  it("drops a search still waiting when Back changes only a filter", () => {
    vi.useFakeTimers();
    const { result } = setup("/list?q=masa");
    act(() => result.current.list.setFilter("status", ["error"]));
    act(() => result.current.list.setSearch("invoice"));
    act(() => result.current.navigate(-1));
    expect(result.current.list.searchInput).toBe("masa");
    act(() => vi.runAllTimers());
    expect(result.current.location.search).toBe("?q=masa");
    expect(result.current.list.state.search).toBe("masa");
  });

  it("restores the search box with Back past a typed search", () => {
    vi.useFakeTimers();
    const { result } = setup("/list?q=first");
    act(() => result.current.list.setFilter("status", ["error"]));
    act(() => result.current.list.setSearch("second"));
    act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS));
    // Search replaced the filter's entry, so one Back goes to before the filter.
    expect(result.current.location.search).toBe("?q=second&status=error");
    act(() => result.current.navigate(-1));
    expect(result.current.list.searchInput).toBe("first");
    expect(result.current.list.state.filters.status).toEqual([]);
  });

  it("still takes a page change made after Back", () => {
    const { result } = setup("/list");
    act(() => result.current.list.setPage(3));
    act(() => result.current.navigate(-1));
    act(() => result.current.list.setPage(2));
    expect(result.current.location.search).toBe("?page=2");
  });

  it("clears search and filters to their defaults, keeping sort and page size", () => {
    const { result } = setup(
      "/list?q=masa&status=error&queue=&sort=name&page=4&pageSize=50&id=7",
    );
    act(() => result.current.list.clear());
    expect(result.current.location.search).toBe("?id=7&sort=name&pageSize=50");
    expect(result.current.list.searchInput).toBe("");
    expect(result.current.list.isFiltered).toBe(false);
  });

  it("clears a search still waiting to reach the URL", () => {
    vi.useFakeTimers();
    const { result } = setup();
    act(() => result.current.list.setSearch("pending"));
    act(() => result.current.list.clear());
    act(() => vi.runAllTimers());
    expect(result.current.location.search).toBe("");
  });

  it("toggles a quick filter on and back to the facet's default", () => {
    const { result } = setup("/list?status=success");
    act(() => result.current.list.toggleQuickFilter("failing"));
    expect(result.current.list.state.filters.status).toEqual(["error"]);
    expect(result.current.list.activeQuickFilters).toEqual(["failing"]);
    act(() => result.current.list.toggleQuickFilter("failing"));
    expect(result.current.list.state.filters.status).toEqual([]);
    expect(result.current.location.search).toBe("");
  });

  it("writes All on a facet with a default as an empty value", () => {
    const { result } = setup();
    act(() => result.current.list.setFilter("queue", []));
    expect(result.current.location.search).toBe("?queue=");
    expect(result.current.list.isFiltered).toBe(true);
  });

  it("goes back to page 1 on a new sort, and keeps the first row in view on a new page size", () => {
    const { result } = setup("/list?page=3");
    act(() => result.current.list.setPage(5));
    expect(result.current.list.state.page).toBe(5);
    act(() =>
      result.current.list.setSort({ columnId: "name", direction: "desc" }),
    );
    expect(result.current.list.state.page).toBe(1);
    act(() => result.current.list.setPage(2));
    act(() => result.current.list.setPageSize(50));
    expect(result.current.location.search).toBe("?sort=-name&pageSize=50");
  });

  it("changes key with search and filters only", () => {
    const { result } = setup();
    const rest = result.current.list.key;
    act(() =>
      result.current.list.setSort({ columnId: "name", direction: "asc" }),
    );
    expect(result.current.list.key).toBe(rest);
    act(() => result.current.list.setFilter("status", ["error"]));
    expect(result.current.list.key).not.toBe(rest);
  });

  it("ignores an unknown facet or quick filter", () => {
    const { result } = setup();
    act(() => {
      // @ts-expect-error: not a facet of this list.
      result.current.list.setFilter("bogus", ["x"]);
      // @ts-expect-error: not a quick filter of this list.
      result.current.list.toggleQuickFilter("bogus");
    });
    expect(result.current.location.search).toBe("");
  });

  it("types values from the config", () => {
    const { result } = setup();
    const status: readonly ("success" | "error")[] =
      result.current.list.state.filters.status;
    expect(status).toEqual([]);
    act(() => {
      // @ts-expect-error: "pending" is not a status option.
      result.current.list.setFilter("status", ["pending"]);
    });
    expect(result.current.location.search).toBe("");
  });
});
