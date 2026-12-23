import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import {
  buildRegistry,
  makeSlot,
  type PluginManifest,
  PluginProvider,
  type ProductLink,
  type SearchProductsProps,
} from "@v1/lib/plugins";
import type { SearchResponse } from "@v1/services/globalSearch";
import {
  apiPath,
  DEFAULT_SESSION,
  delay,
  expectNoA11yViolations,
  HttpResponse,
  http,
  mockApi,
  renderV1,
} from "@v1/test";
import { type JSX, useEffect, useState } from "react";
import {
  type NavigateFunction,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { GlobalSearch } from "./GlobalSearch";
import {
  DESCRIPTION_MATCH,
  GlobalSearchPanel,
  type GlobalSearchPanelProps,
  UNAVAILABLE_HINT,
} from "./GlobalSearchPanel";
import { addRecent, recentKey } from "./recent";
import type { SearchUrlResolver } from "./routes";
import { UNSTRACT_SEARCH_SOURCE } from "./sources";

const SEARCH = `*${apiPath(DEFAULT_SESSION, "/search/")}`;
const ORG_NAME = DEFAULT_SESSION.organization.urlName;

/** The registry stub: every page but the connectors page (UN16) is declared. */
const resolveUrl: SearchUrlResolver = (page, pattern, params) =>
  page === "UN16"
    ? null
    : pattern.replace(/:([A-Za-z0-9_]+)/g, (_, name: string) => params[name]);

const RESPONSE: SearchResponse = {
  query: "inv",
  groups: [
    {
      type: "prompt_studio_project",
      label: "Prompt Studio projects",
      has_more: true,
      results: [
        {
          type: "prompt_studio_project",
          id: "p1",
          name: "Invoice parser",
          context: "ana@acme.com",
          match: "name_prefix",
          route: { key: "prompt_studio_project.detail", params: { id: "p1" } },
        },
        {
          type: "prompt_studio_project",
          id: "p2",
          name: "Freight bill audit",
          context: "jon@acme.com",
          match: "description",
          route: { key: "prompt_studio_project.detail", params: { id: "p2" } },
        },
      ],
    },
    {
      type: "workflow",
      label: "Workflows",
      has_more: false,
      results: [
        {
          type: "workflow",
          id: "w1",
          name: "Invoice to ERP sync",
          context: null,
          match: "name",
          route: { key: "workflow.detail", params: { id: "w1" } },
        },
      ],
    },
    {
      type: "connector",
      label: "Connectors",
      has_more: false,
      results: [
        {
          type: "connector",
          id: "c1",
          name: "Invoices SFTP drop",
          context: "sftp",
          match: "name",
          route: { key: "connector.detail", params: { id: "c1" } },
        },
      ],
    },
  ],
  failed_types: [],
};

function mockSearch(
  respond: (url: URL) => Response | Promise<Response> = () =>
    HttpResponse.json(RESPONSE),
): URL[] {
  const seen: URL[] = [];
  mockApi(
    http.get(SEARCH, ({ request }) => {
      const url = new URL(request.url);
      seen.push(url);
      return respond(url);
    }),
  );
  return seen;
}

function Location(): JSX.Element {
  const { pathname, search } = useLocation();
  return <p data-testid="location">{`${pathname}${search}`}</p>;
}

type HarnessProps = Partial<GlobalSearchPanelProps> &
  Readonly<{ onOpenChange?: (open: boolean) => void }>;

function Harness({ onOpenChange, ...props }: HarnessProps): JSX.Element {
  const [open, setOpen] = useState(true);
  return (
    <>
      <Location />
      <GlobalSearchPanel
        resolveUrl={resolveUrl}
        debounceMs={0}
        {...props}
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          onOpenChange?.(next);
        }}
      />
    </>
  );
}

const input = () => screen.getByRole("combobox", { name: "Search" });
const activeOption = () => {
  const id = input().getAttribute("aria-activedescendant");
  return id ? document.getElementById(id) : null;
};
/** The visible state below the search box (the announcer repeats it, hidden). */
const shown = () =>
  within(
    document.querySelector<HTMLElement>('[data-slot="command-empty"]') ??
      document.body,
  );
const option = (name: RegExp | string) => screen.getByRole("option", { name });
const groupNames = () =>
  screen
    .getAllByRole("group")
    .map(
      (group) =>
        document.getElementById(group.getAttribute("aria-labelledby") ?? "")
          ?.textContent,
    );

async function searchFor(text: string, props: HarnessProps = {}) {
  const harness = renderV1(<Harness {...props} />);
  await harness.user.type(input(), text);
  return harness;
}

afterEach(() => localStorage.clear());

describe("before typing", () => {
  it("says what search covers when nothing was opened yet, and sends nothing", () => {
    const seen = mockSearch();
    renderV1(<Harness />);
    expect(
      shown().getByText(/Search projects, workflows, deployments/),
    ).toBeVisible();
    expect(seen).toHaveLength(0);
  });

  it("lists recently opened items, newest first, and reopens one with Enter", async () => {
    const key = recentKey(
      DEFAULT_SESSION.user.id,
      DEFAULT_SESSION.organization.id,
    );
    addRecent(key, {
      type: "workflow",
      id: "w1",
      name: "Invoice to ERP sync",
      label: "Workflows",
      route: { key: "workflow.detail", params: { id: "w1" } },
    });
    addRecent(key, {
      type: "prompt_studio_project",
      id: "p1",
      name: "Invoice parser",
      label: "Prompt Studio projects",
      route: { key: "prompt_studio_project.detail", params: { id: "p1" } },
    });
    const { user } = renderV1(<Harness />);
    const group = screen.getByRole("group", { name: "Recently opened" });
    const rows = within(group).getAllByRole("option");
    expect(rows[0]).toHaveTextContent("Invoice parser");
    expect(rows[1]).toHaveTextContent("Invoice to ERP sync");
    await user.keyboard("{Enter}");
    expect(screen.getByTestId("location")).toHaveTextContent(
      `/${ORG_NAME}/tools/p1`,
    );
  });

  it("clears the results when the query is backspaced below 2 characters", async () => {
    mockSearch();
    const { user } = await searchFor("inv");
    await screen.findByRole("option", { name: /Invoice parser/ });
    await user.type(input(), "{Backspace}{Backspace}");
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    expect(
      shown().getByText("Type at least 2 characters to search."),
    ).toBeVisible();
  });

  it("asks for a second character before searching", async () => {
    const seen = mockSearch();
    await searchFor("i");
    expect(
      shown().getByText("Type at least 2 characters to search."),
    ).toBeVisible();
    expect(seen).toHaveLength(0);
  });
});

describe("results", () => {
  it("groups results by type in the server's order, with their context line", async () => {
    const seen = mockSearch();
    await searchFor("inv");
    await screen.findByRole("option", { name: /Invoice parser/ });
    expect(groupNames()).toEqual([
      "Prompt Studio projects",
      "Workflows",
      "Connectors",
    ]);
    expect(screen.getByText("ana@acme.com")).toBeVisible();
    expect(seen.at(-1)?.searchParams.get("q")).toBe("inv");
  });

  it("waits for the next answer before Enter opens a row", async () => {
    let answer: () => void = () => undefined;
    const answered = new Promise<void>((resolve) => {
      answer = resolve;
    });
    mockSearch(async (url) => {
      if (url.searchParams.get("q") === "inv") {
        return HttpResponse.json(RESPONSE);
      }
      await answered;
      return HttpResponse.json({
        ...RESPONSE,
        query: url.searchParams.get("q") ?? "",
        groups: [RESPONSE.groups[1]],
      });
    });
    const { user } = await searchFor("inv");
    await screen.findByRole("option", { name: /Invoice parser/ });
    await user.type(input(), "oice-2024{Enter}");
    // The rows still on screen answer "inv"; Enter must not open one.
    expect(
      screen.getByRole("option", { name: /Invoice parser/ }),
    ).toBeVisible();
    expect(activeOption()).toBeNull();
    expect(screen.getByTestId("location")).toHaveTextContent(/^\/$/);

    answer();
    await waitFor(() =>
      expect(
        screen.queryByRole("option", { name: /Invoice parser/ }),
      ).not.toBeInTheDocument(),
    );
    await user.keyboard("{Enter}");
    expect(screen.getByTestId("location")).toHaveTextContent(
      `/${ORG_NAME}/workflows/w1`,
    );
  });

  it("does not open a row from the previous answer while the next query debounces", async () => {
    mockSearch();
    const { user } = await searchFor("inv", { debounceMs: 200 });
    await screen.findByRole("option", { name: /Invoice parser/ });
    // Typing returns well inside the 200 ms debounce: "invo" is not asked yet.
    await user.type(input(), "o{Enter}");
    expect(activeOption()).toBeNull();
    expect(screen.getByTestId("location")).toHaveTextContent(/^\/$/);
  });

  it("says when only the description matched", async () => {
    mockSearch();
    await searchFor("inv");
    expect(
      await screen.findByText(`jon@acme.com · ${DESCRIPTION_MATCH}`),
    ).toBeVisible();
  });

  it("shows a row the registry cannot open without a link, and skips it", async () => {
    mockSearch();
    await searchFor("inv");
    const connector = await screen.findByRole("option", {
      name: /Invoices SFTP drop/,
    });
    expect(connector).toHaveAttribute("aria-disabled", "true");
    expect(within(connector).getByText(UNAVAILABLE_HINT)).toBeInTheDocument();
  });

  it("moves with the arrows, Home and End, and opens with Enter, closing the panel", async () => {
    mockSearch();
    const onOpenChange = vi.fn();
    const { user } = await searchFor("inv", { onOpenChange });
    await screen.findByRole("option", { name: /Invoice parser/ });
    expect(activeOption()).toHaveTextContent("Invoice parser");
    await user.keyboard("{ArrowDown}");
    expect(activeOption()).toHaveTextContent("Freight bill audit");
    await user.keyboard("{End}");
    // The connector cannot open, so the last row the keys reach is the workflow.
    expect(activeOption()).toHaveTextContent("Invoice to ERP sync");
    await user.keyboard("{Home}");
    expect(activeOption()).toHaveTextContent("Invoice parser");
    await user.keyboard("{ArrowUp}{Enter}");
    expect(screen.getByTestId("location")).toHaveTextContent(
      `/${ORG_NAME}/workflows/w1`,
    );
    expect(onOpenChange).toHaveBeenCalledWith(false);
    // And it is remembered as recently opened.
    expect(
      localStorage.getItem(
        recentKey(DEFAULT_SESSION.user.id, DEFAULT_SESSION.organization.id),
      ),
    ).toContain("w1");
  });

  it("opens a row by click", async () => {
    mockSearch();
    const { user } = await searchFor("inv");
    await user.click(
      await screen.findByRole("option", { name: /Freight bill/ }),
    );
    expect(screen.getByTestId("location")).toHaveTextContent(
      `/${ORG_NAME}/tools/p2`,
    );
  });

  it("adds a More row only when the type has more and its list can take the query", async () => {
    mockSearch();
    await searchFor("inv");
    await screen.findByRole("option", { name: /Invoice parser/ });
    expect(
      screen.queryByRole("option", { name: /^More/ }),
    ).not.toBeInTheDocument();
  });

  it("opens the filtered list from More once the list search param is known", async () => {
    mockSearch();
    const { user } = await searchFor("inv", {
      source: { ...UNSTRACT_SEARCH_SOURCE, listSearchParam: "q" },
    });
    const more = await screen.findByRole("option", {
      name: "More Prompt Studio projects",
    });
    expect(
      screen.queryByRole("option", { name: "More Workflows" }),
    ).not.toBeInTheDocument();
    await user.click(more);
    expect(screen.getByTestId("location")).toHaveTextContent(
      `/${ORG_NAME}/tools?q=inv`,
    );
  });

  it("filters More by the query its group answered while the next one loads", async () => {
    mockSearch(async (url) => {
      const q = url.searchParams.get("q") ?? "";
      if (q === "invo") {
        await delay("infinite");
      }
      return HttpResponse.json({ ...RESPONSE, query: q });
    });
    const { user } = await searchFor("inv", {
      source: { ...UNSTRACT_SEARCH_SOURCE, listSearchParam: "q" },
    });
    await screen.findByRole("option", { name: "More Prompt Studio projects" });
    await user.type(input(), "o");
    await user.click(
      screen.getByRole("option", { name: "More Prompt Studio projects" }),
    );
    expect(screen.getByTestId("location")).toHaveTextContent(
      `/${ORG_NAME}/tools?q=inv`,
    );
    expect(screen.getByTestId("location")).not.toHaveTextContent("invo");
  });

  it("passes the accessibility scan with results", async () => {
    mockSearch();
    const { portal } = await searchFor("inv");
    await screen.findByRole("option", { name: /Invoice parser/ });
    await expectNoA11yViolations(portal);
  });
});

describe("states", () => {
  it("shows a skeleton while the first results load", async () => {
    mockSearch(async () => {
      await delay("infinite");
      return HttpResponse.json(RESPONSE);
    });
    await searchFor("inv");
    expect(await screen.findByText("Searching")).toBeInTheDocument();
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
  });

  it("says nothing matches, with the query", async () => {
    mockSearch(() =>
      HttpResponse.json({ query: "zzqx", groups: [], failed_types: [] }),
    );
    await searchFor("zzqx");
    expect(await shown().findByText("Nothing matches “zzqx”")).toBeVisible();
  });

  it("does not keep an empty answer on screen while the next query debounces", async () => {
    mockSearch((url) =>
      HttpResponse.json({
        query: url.searchParams.get("q"),
        groups: [],
        failed_types: [],
      }),
    );
    const { user } = await searchFor("zzqx", { debounceMs: 200 });
    await shown().findByText("Nothing matches “zzqx”");
    await user.type(input(), "a");
    // Typing returns well inside the 200 ms debounce: "zzqxa" is not asked yet.
    expect(screen.queryByText(/Nothing matches/)).not.toBeInTheDocument();
    expect(screen.getByText("Searching")).toBeInTheDocument();
    expect(await shown().findByText("Nothing matches “zzqxa”")).toBeVisible();
  });

  it("does not call the next query empty before its answer arrives", async () => {
    mockSearch(async (url) => {
      const q = url.searchParams.get("q") ?? "";
      if (q === "zzqxa") {
        await delay("infinite");
      }
      return HttpResponse.json({ query: q, groups: [], failed_types: [] });
    });
    const { user } = await searchFor("zzqx");
    await shown().findByText("Nothing matches “zzqx”");
    await user.type(input(), "a");
    expect(await screen.findByText("Searching")).toBeInTheDocument();
    expect(screen.queryByText(/Nothing matches/)).not.toBeInTheDocument();
  });

  it("offers Try again when the search is unavailable, and retries", async () => {
    // Only the first search for "inv" fails; typing also searches "in".
    let failed = false;
    mockSearch((url) => {
      if (url.searchParams.get("q") === "inv" && !failed) {
        failed = true;
        return HttpResponse.json(
          {
            type: "server_error",
            errors: [{ code: "search_unavailable", detail: "x" }],
          },
          { status: 503, headers: { "X-Request-ID": "req-43" } },
        );
      }
      return HttpResponse.json(RESPONSE);
    });
    const { user } = await searchFor("inv");
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(
      await screen.findByText("Search isn't available right now"),
    ).toBeVisible();
    expect(screen.getByRole("alert")).toHaveTextContent(
      /only search didn't answer.*Request ID req-43/,
    );
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("option", { name: /Invoice parser/ }),
    ).toBeInTheDocument();
  });

  it("offers no retry when the server says it would not help (500), and shows the request id", async () => {
    mockSearch(() =>
      HttpResponse.json(
        {
          type: "server_error",
          errors: [{ code: "search_failed", detail: "x" }],
        },
        { status: 500, headers: { "X-Request-ID": "req-42" } },
      ),
    );
    await searchFor("inv");
    expect(await screen.findByText("Search failed")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "Try again" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Request ID req-42");
  });

  it.each([
    [
      400,
      "validation_error",
      "Search couldn't use these search terms. Try different ones.",
    ],
    [403, "client_error", "You don't have permission to search here."],
    [409, "client_error", "Search couldn't handle this request."],
  ])("offers no retry for a %i, which a retry would repeat", async (status, type, detail) => {
    mockSearch(() =>
      HttpResponse.json(
        { type, errors: [{ code: "x", detail: "x" }] },
        { status },
      ),
    );
    await searchFor("inv");
    expect(await screen.findByText("Search failed")).toBeVisible();
    expect(screen.getByRole("alert")).toHaveTextContent(detail);
    expect(
      screen.queryByRole("button", { name: "Try again" }),
    ).not.toBeInTheDocument();
  });

  it("shows the results it has and names the types that failed", async () => {
    mockSearch(() =>
      HttpResponse.json({
        ...RESPONSE,
        failed_types: ["connector", "mystery"],
      }),
    );
    await searchFor("inv");
    expect(
      await screen.findByText("Some results may be missing"),
    ).toBeVisible();
    expect(
      screen.getByText("Connectors, mystery couldn't be searched."),
    ).toBeVisible();
    expect(
      screen.getByRole("option", { name: /Invoice parser/ }),
    ).toBeInTheDocument();
  });

  it("never shows failed types as plain no results", async () => {
    mockSearch(() =>
      HttpResponse.json({
        query: "inv",
        groups: [],
        failed_types: ["workflow"],
      }),
    );
    await searchFor("inv");
    expect(
      await screen.findByText(
        "No results for “inv”, but some types couldn't be searched",
      ),
    ).toBeVisible();
    expect(screen.queryByText(/Nothing matches/)).not.toBeInTheDocument();
  });

  it("does not send a query longer than the server accepts", async () => {
    const seen = mockSearch();
    const harness = renderV1(<Harness />);
    fireEvent.change(input(), { target: { value: "x".repeat(101) } });
    expect(
      await shown().findByText("Search terms can be at most 100 characters."),
    ).toBeVisible();
    // Let the debounce settle, so a request it would start has started.
    await delay(50);
    expect(seen).toHaveLength(0);
    harness.unmount();
  });

  it("does not send the overlong query while a shortened one debounces", async () => {
    const seen = mockSearch();
    const { user } = renderV1(<Harness debounceMs={200} />);
    fireEvent.change(input(), { target: { value: "x".repeat(101) } });
    await shown().findByText("Search terms can be at most 100 characters.");
    // Let "x" * 101 become the debounced query before shortening it.
    await delay(300);
    await user.type(input(), "{Backspace}");
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(seen[0].searchParams.get("q")).toHaveLength(100);
    expect(screen.queryByText("Search failed")).not.toBeInTheDocument();
  });
});

describe("closing", () => {
  it("closes with Escape", async () => {
    const onOpenChange = vi.fn();
    const { user } = renderV1(<Harness onOpenChange={onOpenChange} />);
    await user.keyboard("{Escape}");
    expect(onOpenChange).toHaveBeenLastCalledWith(false);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("sends nothing while closed, even when its search goes stale", async () => {
    const seen = mockSearch();
    const { user, queryClient } = await searchFor("inv");
    await screen.findByRole("option", { name: /Invoice parser/ });
    await user.keyboard("{Escape}");
    const before = seen.length;
    await queryClient.invalidateQueries();
    await delay(50);
    expect(seen).toHaveLength(before);
  });

  it("closes with the top-right X", async () => {
    const onOpenChange = vi.fn();
    const { user } = renderV1(<Harness onOpenChange={onOpenChange} />);
    await user.click(screen.getByRole("button", { name: "Close search" }));
    expect(onOpenChange).toHaveBeenLastCalledWith(false);
  });
});

describe("products (cloud)", () => {
  const open = vi.fn();
  const PRODUCTS: readonly ProductLink[] = [
    {
      id: "flow",
      name: "Unstract Flow",
      description: "Agentic workflows",
      open,
    },
    { id: "ds", name: "Document Studio", current: true, open: vi.fn() },
  ];

  it("puts matching products first, with the current one shown but not openable", async () => {
    mockSearch();
    const products = vi.fn(() => PRODUCTS);
    const { user } = await searchFor("inv", { products });
    await screen.findByRole("option", { name: /Invoice parser/ });
    expect(groupNames()[0]).toBe("Products");
    expect(products).toHaveBeenLastCalledWith("inv");
    expect(option(/Document Studio/)).toHaveAttribute("aria-disabled", "true");
    expect(activeOption()).toHaveTextContent("Unstract Flow");
    await user.keyboard("{Enter}");
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("asks for nothing before two characters", () => {
    const products = vi.fn(() => PRODUCTS);
    renderV1(<Harness products={products} />);
    expect(products).not.toHaveBeenCalled();
  });

  it("shows a disabled product without marking it current, and does not open it", async () => {
    mockSearch();
    const busy = vi.fn();
    const { user } = await searchFor("flow", {
      products: () => [
        { id: "flow", name: "Unstract Flow", disabled: true, open: busy },
      ],
    });
    const row = await screen.findByRole("option", { name: /Unstract Flow/ });
    expect(row).toHaveAttribute("aria-disabled", "true");
    expect(row).not.toHaveTextContent("Current");
    await user.click(row);
    expect(busy).not.toHaveBeenCalled();
  });
});

describe("products from the shell.search-products plugin", () => {
  const open = vi.fn();
  function Products({ onSource }: SearchProductsProps): null {
    useEffect(() => {
      onSource((query) =>
        "unstract flow".includes(query)
          ? [{ id: "flow", name: "Unstract Flow", open }]
          : [],
      );
      return () => onSource(undefined);
    }, [onSource]);
    return null;
  }
  const plugin: PluginManifest = {
    id: "switcher",
    distributions: ["cloud"],
    slots: { "shell.search-products": async () => ({ default: Products }) },
  };

  /** Global search with this build's plugins, the query typed into it. */
  async function searchWith(
    distribution: "oss" | "cloud" | "onprem",
    query: string,
  ) {
    mockSearch();
    const slot = makeSlot(buildRegistry([plugin], distribution), vi.fn());
    const { user } = renderV1(
      <PluginProvider slot={slot}>
        <GlobalSearch resolveUrl={resolveUrl} />
      </PluginProvider>,
    );
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.keyboard(query);
    return user;
  }

  it("offers the plugin's products and opens the chosen one, closing the panel", async () => {
    const user = await searchWith("cloud", "flow");
    const row = await screen.findByRole("option", { name: /Unstract Flow/ });
    expect(groupNames()[0]).toBe("Products");
    await user.click(row);
    expect(open).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog", { name: "Search" })).toBeNull();
  });

  it.each([
    "oss",
    "onprem",
  ] as const)("shows no Products group in an %s build without the plugin", async (distribution) => {
    await searchWith(distribution, "flow");
    await screen.findByRole("option", { name: /Invoice parser/ });
    expect(groupNames()).not.toContain("Products");
  });

  it("tells the plugin when search opens and closes", async () => {
    const seen: boolean[] = [];
    const Watching = (props: SearchProductsProps) => {
      seen.push(props.open);
      return null;
    };
    const registry = buildRegistry(
      [
        {
          ...plugin,
          slots: {
            "shell.search-products": async () => ({ default: Watching }),
          },
        },
      ],
      "cloud",
    );
    const { user } = renderV1(
      <PluginProvider slot={makeSlot(registry, vi.fn())}>
        <GlobalSearch resolveUrl={resolveUrl} />
      </PluginProvider>,
    );
    await waitFor(() => expect(seen.at(-1)).toBe(false));
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(seen.at(-1)).toBe(true);
    await user.keyboard("{Escape}");
    expect(seen.at(-1)).toBe(false);
  });

  it("drops the group when the plugin withdraws its source", async () => {
    let withdraw: SearchProductsProps["onSource"] = () => undefined;
    const Withdrawing = (props: SearchProductsProps) => {
      withdraw = props.onSource;
      return <Products {...props} />;
    };
    mockSearch();
    const registry = buildRegistry(
      [
        {
          ...plugin,
          slots: {
            "shell.search-products": async () => ({ default: Withdrawing }),
          },
        },
      ],
      "cloud",
    );
    const { user } = renderV1(
      <PluginProvider slot={makeSlot(registry, vi.fn())}>
        <GlobalSearch resolveUrl={resolveUrl} />
      </PluginProvider>,
    );
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.keyboard("flow");
    await screen.findByRole("option", { name: /Unstract Flow/ });
    act(() => withdraw(undefined));
    expect(screen.queryByRole("option", { name: /Unstract Flow/ })).toBeNull();
  });
});

describe("GlobalSearch", () => {
  it("opens from the trigger and from /, and returns focus to the trigger", async () => {
    const { user } = renderV1(<GlobalSearch resolveUrl={resolveUrl} />);
    const trigger = screen.getByRole("button", { name: "Search" });
    expect(trigger).toHaveAttribute("aria-keyshortcuts");
    await user.click(trigger);
    expect(input()).toHaveFocus();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(trigger).toHaveFocus());
    fireEvent.keyDown(document.body, { key: "/" });
    expect(await screen.findByRole("dialog", { name: "Search" })).toBeVisible();
  });

  it("closes when the path changes, as on Back or Forward", async () => {
    let navigate: NavigateFunction = () => undefined;
    function Navigator(): null {
      navigate = useNavigate();
      return null;
    }
    renderV1(
      <>
        <Navigator />
        <Location />
        <GlobalSearch resolveUrl={resolveUrl} />
      </>,
      { route: "/acme/one" },
    );
    const panel = () => screen.queryByRole("dialog", { name: "Search" });

    fireEvent.keyDown(document.body, { key: "/" });
    expect(panel()).toBeInTheDocument();
    act(() => navigate("/acme/two"));
    expect(screen.getByTestId("location")).toHaveTextContent("/acme/two");
    expect(panel()).toBeNull();

    fireEvent.keyDown(document.body, { key: "/" });
    expect(panel()).toBeInTheDocument();
    act(() => navigate(-1));
    expect(screen.getByTestId("location")).toHaveTextContent("/acme/one");
    expect(panel()).toBeNull();
  });
});
