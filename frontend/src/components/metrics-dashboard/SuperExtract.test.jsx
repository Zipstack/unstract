import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import dayjs from "dayjs";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const get = vi.fn();
const navigate = vi.fn();
const axiosPrivate = { get };

vi.mock("../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => axiosPrivate,
}));
let orgId = "org_test";
vi.mock("../../store/session-store", () => ({
  useSessionStore: () => ({
    sessionDetails: { orgId, orgName: "acme" },
  }),
}));
vi.mock("react-router-dom", async () => ({
  ...(await vi.importActual("react-router-dom")),
  useNavigate: () => navigate,
}));
vi.mock("../navigations/tool-nav-bar/ToolNavBar", () => ({
  ToolNavBar: () => null,
}));

// jsdom has no layout, so recharts draws nothing. List what each bar plots.
vi.mock("recharts", async () => {
  const { Children } = await import("react");
  const BarChart = ({ data, children }) => (
    <ul>
      {Children.toArray(children)
        .flatMap((child) => (Array.isArray(child) ? child : [child]))
        .filter(({ props }) => props.stackId === "usage")
        .map(({ props }) => (
          <li key={props.dataKey} data-testid="plotted">
            {props.name}: {data.map((row) => row[props.dataKey]).join(",")}
          </li>
        ))}
    </ul>
  );
  return {
    ...(await vi.importActual("recharts")),
    BarChart,
    ResponsiveContainer: ({ children }) => children,
  };
});

// Stands in for the calendar, to pick dates directly.
let picker;
let useRealPicker = false;
vi.mock("@/components/ui/shims/antd-datetime", async () => {
  const { RangePicker } = await vi.importActual(
    "@/components/ui/shims/antd-datetime",
  );
  return {
    DatePicker: {
      RangePicker: (props) => {
        picker = props;
        return useRealPicker ? <RangePicker {...props} /> : null;
      },
    },
  };
});

const { MetricsDashboard } = await import("./MetricsDashboard.jsx");
const { MetricsSummary } = await import("./MetricsSummary.jsx");
const { RecentActivity } = await import("./RecentActivity.jsx");
const { fillTrend, formatPeriod, SuperExtractUsage } = await import(
  "./SuperExtractUsage.jsx"
);

const { NOT_REFRESHED, useMetricsOverview, useSuperExtractUsage } =
  await import("../../hooks/useMetricsData");

const metric = (metric_name, total_value) => ({ metric_name, total_value });
const OTHER_TOTALS = [metric("pages_processed", 500), metric("llm_usage", 9)];
const SUPEREXTRACT_TOTALS = [
  metric("superextract_jobs_completed", 10),
  metric("superextract_jobs_failed", 2),
  metric("superextract_jobs_cancelled", 1),
  metric("superextract_pages", 120),
  metric("superextract_cost", 3.456),
];
const row = (values) => ({
  jobs: 0,
  completed: 0,
  failed: 0,
  cancelled: 0,
  pages: 0,
  cost: 0,
  ...values,
});
const USED_TOTALS = {
  jobs: 13,
  completed: 10,
  failed: 2,
  cancelled: 1,
  pages: 120,
  cost: 3.45678,
};
const USAGE = {
  source: "daily",
  start_date: "2026-11-16T00:00:00+00:00",
  end_date: "2026-11-19T00:00:00+00:00",
  totals: row(USED_TOTALS),
  by_extractor: [
    {
      extractor: "multi",
      ...row({ jobs: 6, completed: 6, pages: 80, cost: 3 }),
    },
    {
      extractor: "kv",
      ...row({
        jobs: 7,
        completed: 4,
        failed: 2,
        cancelled: 1,
        pages: 40,
        cost: 0.45678,
      }),
    },
  ],
  by_api_key: [
    {
      api_key_id: "k1",
      api_key_name: "Billing key",
      ...row({ jobs: 9, completed: 9, pages: 100, cost: 3.25678 }),
    },
    {
      api_key_id: null,
      api_key_name: null,
      ...row({
        jobs: 4,
        completed: 1,
        failed: 2,
        cancelled: 1,
        pages: 20,
        cost: 0.2,
      }),
    },
  ],
  daily_trend: [{ date: "2026-11-17", ...row(USED_TOTALS) }],
};

const COLUMNS = ["Jobs", "Completed", "Failed", "Cancelled", "Pages", "Cost"];

const tile = (label) => screen.getByText(label).closest(".summary-card");

beforeEach(() => {
  get.mockReset();
  navigate.mockReset();
  window.sessionStorage.clear();
});

describe("Overview tiles", () => {
  it("shows jobs by outcome, pages and cost", () => {
    render(
      <MetricsSummary
        data={{ totals: [...OTHER_TOTALS, ...SUPEREXTRACT_TOTALS] }}
      />,
    );

    const jobs = within(tile("SuperExtract Jobs"));
    expect(jobs.getByText("13")).toBeInTheDocument();
    expect(
      jobs.getByText("10 completed · 2 failed · 1 cancelled"),
    ).toBeInTheDocument();
    expect(tile("SuperExtract Pages")).toHaveTextContent("120");
    expect(tile("SuperExtract Cost")).toHaveTextContent("$3.46");
    expect(screen.queryByText(/superextract_/)).not.toBeInTheDocument();
  });

  it("says SuperExtract overlaps the pages and cost totals", () => {
    render(
      <MetricsSummary
        data={{ totals: [...OTHER_TOTALS, ...SUPEREXTRACT_TOTALS] }}
      />,
    );

    expect(tile("Pages Processed")).toHaveTextContent("Includes SuperExtract");
    expect(tile("LLM Usage Cost")).toHaveTextContent("Includes SuperExtract");
    expect(tile("SuperExtract Pages")).toHaveTextContent(
      "Overlaps Pages Processed, do not add",
    );
    expect(tile("SuperExtract Cost")).toHaveTextContent(
      "Overlaps LLM Usage Cost, do not add",
    );
  });

  it("does not mention SuperExtract when it was not used", () => {
    render(<MetricsSummary data={{ totals: OTHER_TOTALS }} />);

    expect(tile("Pages Processed")).toBeInTheDocument();
    expect(screen.queryByText(/SuperExtract/)).not.toBeInTheDocument();
  });
});

describe("SuperExtract tab", () => {
  const renderTab = () =>
    render(
      <SuperExtractUsage
        startDate="2026-11-16T00:00:00+00:00"
        endDate="2026-11-19T00:00:00+00:00"
      />,
    );

  it("splits usage by extractor and by API key", async () => {
    get.mockResolvedValue({ data: USAGE });
    renderTab();

    await screen.findByText("Billing key");
    expect(screen.queryByText(/Showing whole months/)).toBeNull();
    const cells = (testId) =>
      within(screen.getByTestId(testId))
        .getAllByRole("row")
        .map((tr) => [...tr.children].map((cell) => cell.textContent));
    expect(cells("superextract-by-extractor")).toEqual([
      ["Extractor", ...COLUMNS],
      ["kv + table", "6", "6", "0", "0", "80", "$3.0000"],
      ["kv", "7", "4", "2", "1", "40", "$0.4568"],
    ]);
    expect(cells("superextract-by-api-key")).toEqual([
      ["API Key", ...COLUMNS],
      ["Billing key", "9", "9", "0", "0", "100", "$3.2568"],
      ["Deleted keys", "4", "1", "2", "1", "20", "$0.2000"],
    ]);
    expect(
      screen.getByText(
        "Do not add these figures to Pages Processed and LLM Usage Cost",
      ),
    ).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith(
      "/api/v1/unstract/org_test/metrics/superextract/?start_date=2026-11-16T00%3A00%3A00%2B00%3A00&end_date=2026-11-19T00%3A00%3A00%2B00%3A00",
    );
  });

  it("plots the selected measure", async () => {
    get.mockResolvedValue({ data: USAGE });
    renderTab();
    await screen.findByText("Billing key");
    const plotted = () =>
      screen.getAllByTestId("plotted").map((bar) => bar.textContent);
    const select = (name) =>
      fireEvent.click(
        within(screen.getByTestId("superextract-trend-measure")).getByText(
          name,
        ),
      );

    expect(plotted()).toEqual([
      "Completed: 0,10,0,0",
      "Failed: 0,2,0,0",
      "Cancelled: 0,1,0,0",
    ]);
    select("Pages");
    expect(plotted()).toEqual(["Pages: 0,120,0,0"]);
    select("Cost");
    expect(plotted()).toEqual(["Cost: 0,3.45678,0,0"]);
  });

  it("shows an empty state for a range without jobs", async () => {
    get.mockResolvedValue({
      data: {
        ...USAGE,
        totals: row({}),
        by_extractor: [],
        by_api_key: [],
        daily_trend: [],
      },
    });
    renderTab();

    expect(
      await screen.findByText("No finished SuperExtract jobs in this period"),
    ).toBeInTheDocument();
  });

  it("shows the error when the request fails", async () => {
    get.mockRejectedValue(new Error("boom"));
    renderTab();

    expect(
      await screen.findByText("Failed to fetch SuperExtract usage"),
    ).toBeInTheDocument();
  });

  it("shows the server's reason for a failure", async () => {
    get.mockRejectedValue({
      response: {
        data: {
          type: "validation_error",
          errors: [{ code: "invalid", detail: "Bad range", attr: null }],
        },
      },
    });
    renderTab();

    expect(await screen.findByText("Bad range")).toBeInTheDocument();
  });

  it("keeps the trend measure and hides old figures on a new range", async () => {
    get.mockResolvedValueOnce({ data: USAGE });
    const { rerender } = renderTab();
    await screen.findByText("Billing key");
    const cost = () =>
      within(screen.getByTestId("superextract-trend-measure")).getByText(
        "Cost",
      );
    const selected = () =>
      cost().closest("button, label, [role=radio]")?.outerHTML;
    const before = selected();
    fireEvent.click(cost());
    const after = selected();
    expect(after).not.toBe(before);

    let resolve;
    get.mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }),
    );
    rerender(
      <SuperExtractUsage
        startDate="2026-11-17T00:00:00+00:00"
        endDate="2026-11-19T00:00:00+00:00"
      />,
    );
    expect(screen.queryByText("Billing key")).not.toBeInTheDocument();

    await act(async () => resolve({ data: USAGE }));
    expect(selected()).toBe(after);
  });

  it("never renders a new range with the old one's figures", async () => {
    get.mockResolvedValue({ data: USAGE });
    const renders = [];
    const { rerender } = renderHook(
      ({ start }) => {
        const { data, loading } = useSuperExtractUsage(start, USAGE.end_date);
        renders.push({ start, data, loading });
      },
      { initialProps: { start: USAGE.start_date } },
    );
    await waitFor(() => expect(renders.at(-1).data).toBe(USAGE));

    const start = "2026-11-17T00:00:00+00:00";
    rerender({ start });
    expect(renders.find((r) => r.start === start)).toEqual({
      start,
      data: null,
      loading: true,
    });
  });

  it("does not reuse another organization's figures", async () => {
    get.mockResolvedValue({ data: USAGE });
    const { result, rerender } = renderHook(() =>
      useSuperExtractUsage(USAGE.start_date, USAGE.end_date),
    );
    await waitFor(() => expect(result.current.data).toBe(USAGE));
    orgId = "org_other";
    try {
      rerender();
      expect(result.current.data).toBeNull();
      await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
      expect(get.mock.calls[1][0]).toContain("/org_other/");
    } finally {
      orgId = "org_test";
    }
  });

  it("keeps a slower load from undoing a refresh", async () => {
    let now = Date.now();
    const clock = vi.spyOn(Date, "now").mockImplementation(() => ++now);
    const replies = [];
    get.mockImplementation(
      () => new Promise((resolve) => replies.push(resolve)),
    );
    const refresh = { current: NOT_REFRESHED };
    const load = () =>
      renderHook(() =>
        useSuperExtractUsage(USAGE.start_date, USAGE.end_date, refresh),
      );
    const reply = (index, data) => act(async () => replies[index]({ data }));
    const old = { ...USAGE, totals: row({}) };

    const { result, unmount } = load();
    act(() => void result.current.refetch());
    await reply(1, USAGE);
    await reply(0, old);
    unmount();
    const second = load();
    expect(second.result.current.data).toEqual(USAGE);
    second.unmount();

    // Refresh with the tab closed while its first load is still out.
    window.sessionStorage.clear();
    const third = load();
    third.unmount();
    refresh.current = { at: Date.now(), pending: true };
    await reply(2, old);
    const fourth = load();
    expect(fourth.result.current.loading).toBe(true);
    expect(get.mock.calls.at(-1)[0]).toContain("refresh=true");
    clock.mockRestore();
  });

  it("keeps a slower overview load from undoing a refresh", async () => {
    let now = Date.now();
    const clock = vi.spyOn(Date, "now").mockImplementation(() => ++now);
    const replies = [];
    get.mockImplementation(
      () => new Promise((resolve) => replies.push(resolve)),
    );
    const load = () =>
      renderHook(() => useMetricsOverview(USAGE.start_date, USAGE.end_date));
    const fresh = { totals: SUPEREXTRACT_TOTALS, daily_trend: [] };

    const { result, unmount } = load();
    act(() => void result.current.refetch());
    await act(async () => replies[1]({ data: fresh }));
    await act(async () =>
      replies[0]({ data: { totals: [], daily_trend: [] } }),
    );
    unmount();
    expect(load().result.current.data).toEqual(fresh);
    clock.mockRestore();
  });

  it.each([
    ["reply", "resolve", { data: { ...USAGE, totals: row({}) } }],
    ["failure", "reject", new Error("late")],
  ])("ignores a slower %s for a range no longer selected", async (_, how, value) => {
    let first;
    get.mockReturnValueOnce(
      new Promise((resolve, reject) => {
        first = { resolve, reject };
      }),
    );
    const { rerender } = renderTab();

    get.mockResolvedValueOnce({ data: USAGE });
    rerender(
      <SuperExtractUsage
        startDate="2026-11-17T00:00:00+00:00"
        endDate="2026-11-19T00:00:00+00:00"
      />,
    );
    await screen.findByText("Billing key");

    await act(async () => {
      first[how](value);
      await new Promise((resolve) => setTimeout(resolve));
    });
    expect(screen.getByText("Billing key")).toBeInTheDocument();
  });
});

describe("fillTrend", () => {
  it("adds the days without jobs", () => {
    expect(fillTrend(USAGE).map((d) => [d.period, d.completed])).toEqual([
      ["2026-11-16", 0],
      ["2026-11-17", 10],
      ["2026-11-18", 0],
      ["2026-11-19", 0],
    ]);
  });

  it.each([
    ["+05:30", "2026-11-12", "2026-11-13", ["11-11", "11-12", "11-13"]],
    ["-08:00", "2026-11-11", "2026-11-12", ["11-11", "11-12", "11-13"]],
  ])("keeps UTC days outside a %s range", (offset, start, end, days) => {
    const usage = {
      ...USAGE,
      start_date: `${start}T00:30:00${offset}`,
      end_date: `${end}T23:30:00${offset}`,
      daily_trend: [
        { date: "2026-11-11", completed: 3 },
        { date: "2026-11-13", completed: 1 },
      ],
    };
    expect(fillTrend(usage).map((d) => d.period.slice(5))).toEqual(days);
  });

  it("uses months for a range read from the monthly table", () => {
    const usage = {
      ...USAGE,
      source: "monthly",
      start_date: "2026-08-15T00:00:00+00:00",
      end_date: "2026-12-15T00:00:00+00:00",
      daily_trend: [
        { date: "2026-10-01", completed: 4 },
        { date: "2026-11-01", completed: 2 },
      ],
    };
    expect(fillTrend(usage).map((d) => [d.period, d.completed])).toEqual([
      ["2026-09", 0],
      ["2026-10", 4],
      ["2026-11", 2],
      ["2026-12", 0],
    ]);
  });

  it("labels periods in UTC", () => {
    vi.stubEnv("TZ", "America/New_York");
    try {
      expect(new Date("2026-11-18").getDate()).toBe(17);
      expect(formatPeriod("2026-11-18")).toBe("Nov 18");
      expect(formatPeriod("2026-11")).toBe("Nov 2026");
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it.each([
    ["2026-08-15", "Sep 2026"],
    ["2026-08-01", "Aug 2026"],
    ["2026-08-31", "Sep 2026"],
    ["2026-12-31", "Jan 2027"],
  ])("names the whole months counted from %s", async (start, first) => {
    const monthly = {
      ...USAGE,
      source: "monthly",
      start_date: `${start}T00:00:00+00:00`,
      end_date: "2027-04-15T00:00:00+00:00",
    };
    const note = `Showing whole months, ${first} to Apr 2027`;
    get.mockResolvedValueOnce({ data: monthly });
    const { unmount } = render(
      <SuperExtractUsage
        startDate={monthly.start_date}
        endDate={monthly.end_date}
      />,
    );
    expect(await screen.findByText(note)).toBeInTheDocument();
    unmount();
    window.sessionStorage.clear();

    get.mockResolvedValueOnce({ data: { ...monthly, totals: row({}) } });
    render(
      <SuperExtractUsage
        startDate={monthly.start_date}
        endDate={monthly.end_date}
      />,
    );
    expect(await screen.findByText(/No finished/)).toBeInTheDocument();
    expect(screen.getByText(note)).toBeInTheDocument();
  });
});

describe("Dashboard", () => {
  const respond = (totals) =>
    get.mockImplementation((url) => {
      if (url.includes("/metrics/overview/")) {
        return Promise.resolve({ data: { totals, daily_trend: [] } });
      }
      if (url.includes("/metrics/superextract/")) {
        return Promise.resolve({ data: USAGE });
      }
      return Promise.resolve({ data: { activity: [] } });
    });
  const renderDashboard = () =>
    render(
      <MemoryRouter>
        <MetricsDashboard />
      </MemoryRouter>,
    );

  it("has a SuperExtract tab once there is usage", async () => {
    respond([...OTHER_TOTALS, ...SUPEREXTRACT_TOTALS]);
    renderDashboard();

    expect(
      await screen.findByRole("tab", { name: /SuperExtract/ }),
    ).toBeInTheDocument();
  });

  const DAY = 24 * 60 * 60 * 1000;
  // Only the overview of the 30-day charts starts 30 days ago once another
  // range is picked.
  const respondByRange = ({ charts, picked }) =>
    get.mockImplementation((url) => {
      const start = new URL(url, "http://x").searchParams.get("start_date");
      if (url.includes("/metrics/overview/")) {
        const is30Days = Date.now() - new Date(start) > 29 * DAY;
        const totals = is30Days ? charts : picked;
        return Promise.resolve({ data: { totals, daily_trend: [] } });
      }
      const data = url.includes("/metrics/superextract/")
        ? USAGE
        : { activity: [] };
      return Promise.resolve({ data });
    });
  const pick = (from, to) => act(async () => picker.onChange([from, to]));
  const daysAgo = (days) => dayjs().subtract(days, "day");
  const tab = () => screen.queryByRole("tab", { name: /SuperExtract/ });
  const openTab = async () => {
    const trigger = await screen.findByRole("tab", { name: /SuperExtract/ });
    fireEvent.mouseDown(trigger, { button: 0 });
    fireEvent.click(trigger);
    await screen.findByText("Billing key");
  };
  const refresh = async () => {
    const icon = document.querySelector(".lucide-rotate-cw");
    await act(async () => fireEvent.click(icon.closest("button")));
  };
  const requests = (path) =>
    get.mock.calls.map(([url]) => url).filter((url) => url.includes(path));
  const USED = [...OTHER_TOTALS, ...SUPEREXTRACT_TOTALS];

  it.each([
    ["the selected range", { charts: OTHER_TOTALS, picked: USED }, true],
    ["the last 30 days", { charts: USED, picked: OTHER_TOTALS }, true],
    ["neither", { charts: OTHER_TOTALS, picked: OTHER_TOTALS }, false],
  ])("shows the tab for usage in %s", async (_, totals, shown) => {
    respondByRange(totals);
    renderDashboard();
    await pick(daysAgo(7), daysAgo(0));

    await waitFor(() => expect(Boolean(tab())).toBe(shown));
  });

  it("keeps an open tab when the new data has no usage", async () => {
    respondByRange({ charts: USED, picked: USED });
    renderDashboard();
    await openTab();

    respondByRange({ charts: OTHER_TOTALS, picked: OTHER_TOTALS });
    await refresh();
    expect(tab()).toBeInTheDocument();
  });

  it("waits for both dates before loading a new range", async () => {
    respond(USED);
    renderDashboard();
    await openTab();
    const before = get.mock.calls.length;

    await pick(daysAgo(7), null);
    expect(picker.value[1]).toBeNull();
    expect(get.mock.calls).toHaveLength(before);
    expect(screen.getByText("Billing key")).toBeInTheDocument();

    await pick(daysAgo(7), daysAgo(1));
    expect(get.mock.calls.length).toBeGreaterThan(before);
  });

  it("refreshes the overview and the open tab past the caches", async () => {
    respond(USED);
    renderDashboard();
    await openTab();
    get.mockClear();

    await refresh();
    for (const path of ["/metrics/overview/", "/metrics/superextract/"]) {
      expect(requests(path).length).toBeGreaterThan(0);
      expect(requests(path).every((u) => u.includes("refresh=true"))).toBe(
        true,
      );
    }
  });

  it("loads the tab fresh after a refresh while it was closed", async () => {
    respond(USED);
    renderDashboard();
    await screen.findByRole("tab", { name: /SuperExtract/ });
    await refresh();
    expect(requests("/metrics/superextract/")).toHaveLength(0);

    await openTab();
    expect(requests("/metrics/superextract/")).toHaveLength(1);
    expect(requests("/metrics/superextract/")[0]).toContain("refresh=true");
  });

  it("skips the server cache only once per refresh", async () => {
    respond(USED);
    renderDashboard();
    await openTab();
    for (let press = 0; press < 2; press += 1) {
      await refresh();
      get.mockClear();
      await pick(daysAgo(7 + press), daysAgo(0));
      for (const path of ["/metrics/overview/", "/metrics/superextract/"]) {
        expect(requests(path)).toHaveLength(1);
        expect(requests(path)[0]).not.toContain("refresh");
      }
      get.mockClear();
    }
  });

  it("keeps 31 picked days within the deployment tab's limit", async () => {
    respond(USED);
    renderDashboard();
    const trigger = await screen.findByRole("tab", { name: /Deployment/ });
    fireEvent.mouseDown(trigger, { button: 0 });
    fireEvent.click(trigger);
    const day = (n) => daysAgo(n).startOf("day");
    const loaded = async (from, to) => {
      get.mockClear();
      await pick(day(from), day(to));
      const { searchParams } = new URL(
        requests("/metrics/workflow-token-usage/")[0],
        "http://x",
      );
      return ["start_date", "end_date"].map((k) => dayjs(searchParams.get(k)));
    };

    // Sent whole, up to the last day's midnight.
    const [start, end] = await loaded(35, 5);
    expect([start.isSame(day(35)), end.isSame(day(5))]).toEqual([true, true]);
    // Shorter: all of the last day. Longer: left for the server to limit.
    for (const from of [34, 60]) {
      const [, last] = await loaded(from, 5);
      expect(last.isSame(day(5).endOf("day"), "second")).toBe(true);
    }
  });

  const past = [daysAgo(20), daysAgo(10)].map((d) => d.startOf("day"));
  const showOverview = () => {
    const overview = screen.getByRole("tab", { name: /Overview/ });
    fireEvent.mouseDown(overview, { button: 0 });
    fireEvent.click(overview);
  };

  it("reloads a range seen before a refresh made on another tab", async () => {
    respond(USED);
    renderDashboard();
    await screen.findByRole("tab", { name: /SuperExtract/ });
    await pick(...past);
    await openTab();
    showOverview();
    await refresh();
    const recent = [daysAgo(7), daysAgo(0)];
    await pick(...recent);
    await openTab();
    get.mockClear();

    await pick(...past);
    expect(requests("/metrics/superextract/")).toHaveLength(1);
    await pick(...recent);
    expect(requests("/metrics/superextract/")).toHaveLength(1);
  });

  it("keeps a refreshed overview that arrives after the range changed", async () => {
    respond(OTHER_TOTALS);
    renderDashboard();
    await screen.findByRole("tab", { name: /Overview/ });
    await pick(...past);
    const late = [];
    get.mockImplementation((url) =>
      url.includes("/metrics/overview/")
        ? new Promise((resolve) => late.push(resolve))
        : Promise.resolve({ data: { activity: [] } }),
    );
    await refresh();

    respond(OTHER_TOTALS);
    await pick(daysAgo(7), daysAgo(0));
    await act(async () => late[0]({ data: { totals: USED, daily_trend: [] } }));
    expect(screen.queryByText("SuperExtract Jobs")).toBeNull();
    get.mockClear();

    await pick(...past);
    expect(screen.getByText("SuperExtract Jobs")).toBeInTheDocument();
    expect(requests("/metrics/overview/")).toHaveLength(0);
  });

  it.each([
    ["is still running", () => new Promise(() => {})],
    ["failed", () => Promise.reject(new Error("boom"))],
  ])("does not go back to cached figures when a refresh %s", async (_, reply) => {
    respond(USED);
    renderDashboard();
    await openTab();

    const answer = get.getMockImplementation();
    get.mockImplementation((url) =>
      url.includes("/metrics/superextract/") ? reply() : answer(url),
    );
    await refresh();
    const overview = screen.getByRole("tab", { name: /Overview/ });
    fireEvent.mouseDown(overview, { button: 0 });
    fireEvent.click(overview);
    get.mockClear();
    get.mockImplementation(answer);

    await openTab();
    expect(requests("/metrics/superextract/")).toHaveLength(1);
  });

  it("includes all of the last picked day", async () => {
    respond(USED);
    renderDashboard();
    await openTab();
    get.mockClear();

    const day = (n) => daysAgo(n).startOf("day");
    await pick(day(5), day(3));
    await pick(day(5), day(0));
    const ends = requests("/metrics/superextract/").map((url) =>
      dayjs(new URL(url, "http://x").searchParams.get("end_date")),
    );
    expect(ends[0].isSame(day(3).endOf("day"), "second")).toBe(true);
    // Today ends now.
    expect(Math.abs(ends[1].diff(dayjs(), "minute"))).toBe(0);
  });

  it("keeps a preset at its own length", async () => {
    respond(USED);
    renderDashboard();
    await openTab();
    get.mockClear();

    const preset = picker.presets.find((p) => p.label === "Last 7 Days");
    // The preset is made when the page renders and picked later.
    const [from, to] = preset.value.map((at) => at.subtract(2, "second"));
    await pick(from, to);
    const sent = new URL(requests("/metrics/superextract/")[0], "http://x")
      .searchParams;
    expect(sent.get("start_date")).toBe(from.format());
    expect(sent.get("end_date")).toBe(to.format());
  });

  it.each([
    ["reply", "resolve", { data: { totals: OTHER_TOTALS, daily_trend: [] } }],
    ["failure", "reject", new Error("late")],
  ])("keeps the tiles of a new range when an old %s arrives", async (_, how, value) => {
    respond(OTHER_TOTALS);
    renderDashboard();
    await screen.findByRole("tab", { name: /Overview/ });
    const answer = get.getMockImplementation();
    const late = [];
    get.mockImplementation((url) =>
      url.includes("/metrics/overview/")
        ? new Promise((resolve, reject) => late.push({ resolve, reject }))
        : answer(url),
    );
    await refresh();

    respond(USED);
    await pick(daysAgo(7), daysAgo(0));
    expect(screen.getByText("SuperExtract Jobs")).toBeInTheDocument();

    // The tiles' request is sent first, then the charts'.
    await act(async () => late[0][how](value));
    expect(screen.getByText("SuperExtract Jobs")).toBeInTheDocument();
    expect(screen.queryByText("Error loading metrics")).toBeNull();
  });

  it("drops an unfinished pick when the calendar closes", async () => {
    respond(USED);
    renderDashboard();
    await openTab();
    const complete = picker.value;

    await pick(daysAgo(7), null);
    expect(picker.value[1]).toBeNull();
    await act(async () => picker.onOpenChange(false));
    expect(picker.value).toEqual(complete);
  });

  it("drops an unfinished pick when the tab changes", async () => {
    respond(USED);
    renderDashboard();
    await screen.findByText("SuperExtract Jobs");
    const complete = picker.value;

    await pick(daysAgo(7), null);
    expect(picker.value[1]).toBeNull();
    await openTab();
    expect(picker.value).toEqual(complete);
  });

  it("starts a new range after a pick abandoned on another tab", async () => {
    useRealPicker = true;
    try {
      respond(USED);
      renderDashboard();
      await screen.findByText("SuperExtract Jobs");
      const clickDay = async (day) => {
        if (!screen.queryAllByRole("grid").length) {
          fireEvent.click(screen.getByRole("button", { name: /→/ }));
        }
        const cells = await screen.findAllByText(day, { selector: "button" });
        fireEvent.click(cells[0]);
      };

      await clickDay("10");
      expect(picker.value[1]).toBeNull();
      await openTab();
      await clickDay("12");
      expect(picker.value[0].date()).toBe(12);
      expect(picker.value[1]).toBeNull();
    } finally {
      useRealPicker = false;
    }
  });

  it("shows a new overview error after the charts' was closed", async () => {
    get.mockRejectedValue(new Error("boom"));
    renderDashboard();
    const charts = await screen.findByText("Error loading the 30-day charts");
    const overviewError = () => screen.queryByText("Error loading metrics");
    expect(overviewError()).toBeInTheDocument();
    for (const title of [charts, overviewError()]) {
      const alert = title.closest("[role=alert], .metrics-error");
      fireEvent.click(within(alert).getByRole("button"));
    }
    expect(overviewError()).not.toBeInTheDocument();

    await pick(daysAgo(7), daysAgo(0));
    expect(overviewError()).toBeInTheDocument();
  });

  it("says when the 30-day data cannot be loaded", async () => {
    respond(OTHER_TOTALS);
    const answer = get.getMockImplementation();
    get.mockImplementation((url) => {
      const start = new URL(url, "http://x").searchParams.get("start_date");
      return url.includes("/metrics/overview/") &&
        Date.now() - new Date(start) > 29 * DAY
        ? Promise.reject(new Error("boom"))
        : answer(url);
    });
    renderDashboard();
    await pick(daysAgo(7), daysAgo(0));

    expect(
      await screen.findByText("Failed to fetch overview"),
    ).toBeInTheDocument();
  });

  it("says when recent activity cannot be loaded", async () => {
    respond(OTHER_TOTALS);
    const answer = get.getMockImplementation();
    get.mockImplementation((url) =>
      url.includes("/metrics/recent-activity/")
        ? Promise.reject(new Error("boom"))
        : answer(url),
    );
    renderDashboard();

    expect(
      await screen.findByText("Failed to fetch activity"),
    ).toBeInTheDocument();
  });

  it("has no SuperExtract tab, tile or request without usage", async () => {
    respond(OTHER_TOTALS);
    renderDashboard();

    await screen.findByText("Pages Processed");
    expect(screen.queryByText(/SuperExtract/)).not.toBeInTheDocument();
    expect(
      get.mock.calls.some(([url]) => url.includes("/metrics/superextract/")),
    ).toBe(false);
  });
});

describe("Recent Activity", () => {
  const job = (values) => ({
    id: "job-1",
    execution_id: "job-1",
    type: "superextract",
    file_name: "invoice.pdf",
    status: "COMPLETED",
    created_at: "2026-11-18T10:00:00+00:00",
    extractor: "multi",
    ...values,
  });
  const renderJob = (values) =>
    render(<RecentActivity data={{ activity: [job(values)] }} />);

  it("names the document and opens the job's logs", () => {
    renderJob();

    expect(screen.getByText(/SuperExtract/)).toHaveTextContent(
      "SuperExtract (kv + table)",
    );
    fireEvent.click(screen.getByText("invoice.pdf"));
    expect(navigate).toHaveBeenCalledWith(
      "/acme/logs/AGENT_KV/job-1",
      expect.anything(),
    );
  });

  it.each([
    ["COMPLETED", "Completed"],
    ["FAILED", "Failed"],
    ["CANCELLED", "Cancelled"],
    ["RUNNING", "Processing"],
    ["DISPATCHED", "Queued"],
    ["PENDING", "Queued"],
  ])("shows a %s job as %s", (status, label) => {
    renderJob({ status });

    expect(screen.getByText(label)).toBeInTheDocument();
  });
});
