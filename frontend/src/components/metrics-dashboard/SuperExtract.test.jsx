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
vi.mock("../../store/session-store", () => ({
  useSessionStore: () => ({
    sessionDetails: { orgId: "org_test", orgName: "acme" },
  }),
}));
vi.mock("react-router-dom", async () => ({
  ...(await vi.importActual("react-router-dom")),
  useNavigate: () => navigate,
}));
vi.mock("../navigations/tool-nav-bar/ToolNavBar", () => ({
  ToolNavBar: () => null,
}));

// Stands in for the calendar, to pick dates directly.
let picker;
vi.mock("@/components/ui/shims/antd-datetime", () => ({
  DatePicker: {
    RangePicker: (props) => {
      picker = props;
      return null;
    },
  },
}));

const { MetricsDashboard } = await import("./MetricsDashboard.jsx");
const { MetricsSummary } = await import("./MetricsSummary.jsx");
const { RecentActivity } = await import("./RecentActivity.jsx");
const { fillTrend, SuperExtractUsage } = await import(
  "./SuperExtractUsage.jsx"
);

const { useSuperExtractUsage } = await import("../../hooks/useMetricsData");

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
const USAGE = {
  source: "daily",
  start_date: "2026-11-16T00:00:00+00:00",
  end_date: "2026-11-19T00:00:00+00:00",
  totals: row({ jobs: 13, completed: 10, failed: 2, cancelled: 1 }),
  by_extractor: [
    { extractor: "multi", ...row({ jobs: 8, completed: 8, pages: 80 }) },
    { extractor: "kv", ...row({ jobs: 5, completed: 2, failed: 2 }) },
  ],
  by_api_key: [
    {
      api_key_id: "k1",
      api_key_name: "Billing key",
      ...row({ jobs: 9, completed: 9, cost: 1.23456 }),
    },
    {
      api_key_id: null,
      api_key_name: null,
      ...row({ jobs: 4, completed: 1, failed: 2, cancelled: 1 }),
    },
  ],
  daily_trend: [
    { date: "2026-11-17T00:00:00+00:00", ...row({ jobs: 13, completed: 10 }) },
  ],
};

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

    const multi = (await screen.findByText("kv + table")).closest("tr");
    expect(multi).toHaveTextContent("80");
    expect(screen.getByText("Billing key").closest("tr")).toHaveTextContent(
      "$1.2346",
    );
    expect(screen.getByText("Deleted keys")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Do not add these figures to Pages Processed and LLM Usage Cost",
      ),
    ).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith(
      "/api/v1/unstract/org_test/metrics/superextract/?start_date=2026-11-16T00%3A00%3A00%2B00%3A00&end_date=2026-11-19T00%3A00%3A00%2B00%3A00",
    );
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

  it("ignores a slower response for a range no longer selected", async () => {
    let resolveFirst;
    get.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveFirst = resolve;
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

    resolveFirst({ data: { ...USAGE, totals: row({}) } });
    await new Promise((resolve) => setTimeout(resolve));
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
        { date: "2026-11-11T00:00:00+00:00", completed: 3 },
        { date: "2026-11-13T00:00:00+00:00", completed: 1 },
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
        { date: "2026-09-01T00:00:00+00:00", completed: 4 },
        { date: "2026-11-01T00:00:00+00:00", completed: 2 },
      ],
    };
    expect(fillTrend(usage).map((d) => [d.period, d.completed])).toEqual([
      ["2026-09", 4],
      ["2026-10", 0],
      ["2026-11", 2],
      ["2026-12", 0],
    ]);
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
