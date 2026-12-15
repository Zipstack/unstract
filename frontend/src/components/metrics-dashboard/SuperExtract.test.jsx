import { fireEvent, render, screen, within } from "@testing-library/react";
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

const { MetricsDashboard } = await import("./MetricsDashboard.jsx");
const { MetricsSummary } = await import("./MetricsSummary.jsx");
const { RecentActivity } = await import("./RecentActivity.jsx");
const { fillTrend, SuperExtractUsage } = await import(
  "./SuperExtractUsage.jsx"
);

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

  it("says SuperExtract is already in the pages and cost totals", () => {
    render(
      <MetricsSummary
        data={{ totals: [...OTHER_TOTALS, ...SUPEREXTRACT_TOTALS] }}
      />,
    );

    expect(tile("Pages Processed")).toHaveTextContent("Includes SuperExtract");
    expect(tile("LLM Usage Cost")).toHaveTextContent("Includes SuperExtract");
    expect(tile("SuperExtract Pages")).toHaveTextContent(
      "Already in Pages Processed",
    );
    expect(tile("SuperExtract Cost")).toHaveTextContent(
      "Already in LLM Usage Cost",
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
        "Already included in Pages Processed and LLM Usage Cost",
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
