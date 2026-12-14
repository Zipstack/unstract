import { describe, expect, it } from "vitest";
import {
  defaultListState,
  defineListState,
  filtersAtDefault,
  listConfigProblems,
  listStateKey,
  parseListState,
  sameValues,
  serializeListState,
  toOrdering,
} from "./url";

const CONFIG = defineListState({
  filters: {
    status: {
      label: "Status",
      multiple: true,
      options: [
        { value: "success", label: "Success" },
        { value: "error", label: "Error" },
        { value: "inactive", label: "Inactive" },
      ],
    },
    owner: { label: "Owner" },
    queue: {
      label: "Queue",
      options: [
        { value: "open", label: "Open" },
        { value: "closed", label: "Closed" },
      ],
      defaultValue: ["open"],
    },
  },
  sorts: [
    { columnId: "name", label: "Name" },
    { columnId: "lastRun", label: "Last run" },
  ],
  defaultSort: { columnId: "lastRun", direction: "desc" },
});

const parse = (query: string) =>
  parseListState(CONFIG, new URLSearchParams(query));
const write = (state: ReturnType<typeof parse>, base = "") =>
  serializeListState(CONFIG, state, new URLSearchParams(base)).toString();

describe("parseListState", () => {
  it("gives the defaults for an empty URL", () => {
    expect(parse("")).toEqual({
      search: "",
      filters: { status: [], owner: [], queue: ["open"] },
      sort: { columnId: "lastRun", direction: "desc" },
      page: 1,
      pageSize: 25,
    });
  });

  it("reads a pasted URL", () => {
    expect(
      parse(
        "q=%20masa%20&status=error&status=success&owner=u1&queue=closed&sort=name&page=3&pageSize=50",
      ),
    ).toEqual({
      search: "masa",
      // Menu order, not URL order.
      filters: {
        status: ["success", "error"],
        owner: ["u1"],
        queue: ["closed"],
      },
      sort: { columnId: "name", direction: "asc" },
      page: 3,
      pageSize: 50,
    });
  });

  it("drops values a facet does not offer, and repeats", () => {
    expect(
      parse("status=error&status=bogus&status=error").filters.status,
    ).toEqual(["error"]);
  });

  it("falls back to the default when nothing valid is left", () => {
    expect(parse("queue=bogus").filters.queue).toEqual(["open"]);
    expect(parse("status=bogus").filters.status).toEqual([]);
  });

  it("reads an explicit empty value as All", () => {
    expect(parse("queue=").filters.queue).toEqual([]);
  });

  it("keeps the first value of a single-value facet", () => {
    expect(parse("queue=closed&queue=open").filters.queue).toEqual(["closed"]);
  });

  it("keeps any value of a facet without static options", () => {
    expect(parse("owner=a&owner=b").filters.owner).toEqual(["a"]);
  });

  it("reads descending, no sort, and drops an unknown sort", () => {
    expect(parse("sort=-name").sort).toEqual({
      columnId: "name",
      direction: "desc",
    });
    expect(parse("sort=").sort).toBeNull();
    expect(parse("sort=bogus").sort).toEqual({
      columnId: "lastRun",
      direction: "desc",
    });
    expect(parse("sort=-").sort).toEqual({
      columnId: "lastRun",
      direction: "desc",
    });
  });

  it("accepts any sort column when the list declares no sorts", () => {
    const open = defineListState({});
    expect(
      parseListState(open, new URLSearchParams("sort=-anything")).sort,
    ).toEqual({
      columnId: "anything",
      direction: "desc",
    });
  });

  it("ignores a page or page size that is not a positive whole number it offers", () => {
    for (const page of ["0", "-1", "1.5", "abc", "01", "99999999999"]) {
      expect(parse(`page=${page}`).page, page).toBe(1);
    }
    expect(parse("pageSize=7").pageSize).toBe(25);
    expect(parse("pageSize=100").pageSize).toBe(100);
  });
});

describe("serializeListState", () => {
  it("leaves defaults out", () => {
    expect(write(defaultListState(CONFIG))).toBe("");
  });

  it("round-trips a full state", () => {
    const query =
      "q=masa&status=success&status=error&owner=u1&queue=&sort=-name&page=2&pageSize=50";
    expect(write(parse(query))).toBe(query);
    expect(parse(write(parse(query)))).toEqual(parse(query));
  });

  it("writes no sort as an empty value when the list has a default sort", () => {
    expect(write({ ...defaultListState(CONFIG), sort: null })).toBe("sort=");
  });

  it("keeps parameters the list does not own and replaces its own", () => {
    expect(write(parse("status=error"), "id=42&status=success&page=3")).toBe(
      "id=42&status=error",
    );
  });

  it("drops invalid values on the way out too", () => {
    const state = parse("");
    expect(
      write({
        ...state,
        filters: { ...state.filters, status: ["error", "bogus" as "error"] },
      }),
    ).toBe("status=error");
  });

  it("trims the search", () => {
    expect(write({ ...parse(""), search: "  a b " })).toBe("q=a+b");
  });

  it("names every parameter with the prefix", () => {
    const runs = defineListState({
      prefix: "runs.",
      filters: { status: { label: "Status" } },
    });
    const state = parseListState(
      runs,
      new URLSearchParams("runs.q=x&runs.status=ok&runs.page=2&q=other"),
    );
    expect(state.search).toBe("x");
    expect(state.filters.status).toEqual(["ok"]);
    expect(state.page).toBe(2);
    expect(
      serializeListState(
        runs,
        state,
        new URLSearchParams("q=other"),
      ).toString(),
    ).toBe("q=other&runs.q=x&runs.status=ok&runs.page=2");
  });
});

describe("listStateKey", () => {
  it("changes with search and filters, not with sort or page, nor with value order", () => {
    const base = parse("status=success&status=error");
    expect(listStateKey({ ...base, sort: null, page: 4 })).toBe(
      listStateKey(base),
    );
    expect(
      listStateKey({
        ...base,
        filters: { ...base.filters, status: ["error", "success"] },
      }),
    ).toBe(listStateKey(base));
    expect(listStateKey({ ...base, search: "x" })).not.toBe(listStateKey(base));
    expect(listStateKey(parse("status=error"))).not.toBe(listStateKey(base));
  });
});

describe("sameValues", () => {
  it("compares the values as sets, in any order", () => {
    expect(sameValues(["a", "b"], ["b", "a"])).toBe(true);
    expect(sameValues(["a", "a"], ["a", "b"])).toBe(false);
    expect(sameValues(["a", "b"], ["a", "a"])).toBe(false);
    expect(sameValues(["a", "a"], ["a"])).toBe(true);
    expect(sameValues([], [])).toBe(true);
  });
});

describe("filtersAtDefault", () => {
  it("compares each facet with its default", () => {
    expect(filtersAtDefault(CONFIG, parse("").filters)).toBe(true);
    expect(filtersAtDefault(CONFIG, parse("queue=").filters)).toBe(false);
    expect(filtersAtDefault(CONFIG, parse("status=error").filters)).toBe(false);
  });
});

describe("listConfigProblems", () => {
  it("accepts a valid config", () => {
    expect(listConfigProblems(CONFIG)).toEqual([]);
  });

  it("names every problem", () => {
    expect(
      listConfigProblems({
        filters: {
          q: { label: "Q" },
          dup: {
            label: "Dup",
            options: [
              { value: "a", label: "A" },
              { value: "a", label: "A" },
            ],
          },
          empty: { label: "Empty", options: [{ value: "", label: "None" }] },
          single: { label: "Single", defaultValue: ["a", "b"] },
          twice: { label: "Twice", multiple: true, defaultValue: ["a", "a"] },
          stray: {
            label: "Stray",
            options: [{ value: "a", label: "A" }],
            defaultValue: ["z"],
          },
        },
        quickFilters: {
          ghost: { label: "Ghost", set: { missing: ["x"] } },
          many: { label: "Many", set: { single: ["a", "c"] } },
          rest: { label: "Rest", set: { stray: ["z"] } },
          echo: { label: "Echo", set: { twice: ["b", "b"] } },
          odd: { label: "Odd", set: { stray: ["pending"] } },
        },
        sorts: [{ columnId: "name", label: "Name" }],
        defaultSort: { columnId: "other", direction: "asc" },
        defaultPageSize: 30,
      }),
    ).toEqual([
      'facet "q" uses a reserved parameter name',
      'facet "dup" repeats an option value',
      'facet "empty" has an empty option value',
      'single-value facet "single" has several defaults',
      'facet "twice" repeats a default value',
      'facet "stray" defaults to a value it does not offer',
      'quick filter "ghost" sets unknown facet "missing"',
      'quick filter "many" sets several values on single-value facet "single"',
      'quick filter "rest" sets a value "stray" does not offer',
      'quick filter "rest" sets only the facets\' defaults',
      'quick filter "echo" repeats a value on "twice"',
      'quick filter "odd" sets a value "stray" does not offer',
      'default sort "other" is not in sorts',
      "default page size 30 is not in pageSizes",
    ]);
  });

  it("checks the implicit page size against the sizes offered", () => {
    expect(listConfigProblems({ pageSizes: [20, 40] })).toEqual([
      "default page size 25 is not in pageSizes",
    ]);
    expect(
      listConfigProblems({ pageSizes: [20, 40], defaultPageSize: 20 }),
    ).toEqual([]);
  });

  it("makes defineListState throw", () => {
    expect(() =>
      defineListState({ filters: { page: { label: "Page" } } }),
    ).toThrow(/reserved parameter name/);
  });
});

describe("toOrdering", () => {
  it("gives DRF's ordering value", () => {
    expect(toOrdering(null)).toBeUndefined();
    expect(toOrdering({ columnId: "name", direction: "asc" })).toBe("name");
    expect(
      toOrdering(
        { columnId: "lastRun", direction: "desc" },
        { lastRun: "last_run_at" },
      ),
    ).toBe("-last_run_at");
  });

  it("reads only the map's own keys, so a URL column id cannot reach Object.prototype", () => {
    for (const columnId of ["constructor", "toString", "__proto__"]) {
      expect(toOrdering({ columnId, direction: "desc" }, {})).toBe(
        `-${columnId}`,
      );
    }
  });
});
