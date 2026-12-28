import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const get = vi.fn();
const axiosPrivate = { get };

vi.mock("../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => axiosPrivate,
}));
vi.mock("../../store/session-store", () => ({
  useSessionStore: () => ({ sessionDetails: { orgId: "org_test" } }),
}));

vi.mock("../navigations/tool-nav-bar/ToolNavBar", () => ({
  ToolNavBar: () => null,
}));

const { DeploymentUsageTable } = await import("./LLMUsageTable.jsx");
const { MetricsDashboard } = await import("./MetricsDashboard.jsx");

const TOTALS = { total: 270373, deployments: 270337, other: 36 };
// As the reader's locale groups digits.
const shown = Object.fromEntries(
  Object.entries(TOTALS).map(([key, value]) => [key, value.toLocaleString()]),
);
const RANGE = {
  startDate: "2026-11-20T18:30:00.000Z",
  endDate: "2026-12-21T06:00:00.000Z",
  overviewStart: "2026-11-21T00:00:00+05:30",
  overviewEnd: "2026-12-21T11:30:00+05:30",
};

const respond = (totals) =>
  get.mockImplementation((url) =>
    url.includes("/metrics/page-totals/")
      ? totals()
      : Promise.resolve({ data: { deployments: [] } }),
  );
const totalsRequests = () =>
  get.mock.calls
    .map(([url]) => new URL(url, "http://x"))
    .filter(({ pathname }) => pathname.endsWith("/metrics/page-totals/"));

describe("DeploymentUsageTable page totals", () => {
  beforeEach(() => {
    sessionStorage.clear();
    get.mockReset();
  });

  it("shows the total, deployments and Prompt Studio pages", async () => {
    respond(() => Promise.resolve({ data: TOTALS }));
    render(<DeploymentUsageTable {...RANGE} />);

    expect(await screen.findByText(shown.total)).toBeInTheDocument();
    expect(screen.getByText(shown.deployments)).toBeInTheDocument();
    expect(screen.getByText(shown.other)).toBeInTheDocument();
    expect(screen.getByText(/Prompt Studio and other/)).toBeInTheDocument();
  });

  it("asks for the overview's dates, which keep the UTC offset", async () => {
    respond(() => Promise.resolve({ data: TOTALS }));
    render(<DeploymentUsageTable {...RANGE} />);
    await screen.findByText(shown.total);

    const [{ searchParams }] = totalsRequests();
    expect(searchParams.get("start_date")).toBe(RANGE.overviewStart);
    expect(searchParams.get("end_date")).toBe(RANGE.overviewEnd);
  });

  it("refreshes the totals past the caches with the table", async () => {
    respond(() => Promise.resolve({ data: TOTALS }));
    const refetchRef = { current: null };
    render(<DeploymentUsageTable {...RANGE} refetchRef={refetchRef} />);
    await screen.findByText(shown.total);
    get.mockClear();

    await act(async () => refetchRef.current());
    const urls = get.mock.calls.map(([url]) => url);
    expect(urls).toHaveLength(2);
    expect(urls.every((url) => url.includes("refresh=true"))).toBe(true);
  });

  it("loads the totals fresh after a refresh on the overview", async () => {
    respond(() => Promise.resolve({ data: TOTALS }));
    render(
      <MemoryRouter>
        <MetricsDashboard />
      </MemoryRouter>,
    );
    const open = async (name) => {
      const tab = await screen.findByRole("tab", { name });
      fireEvent.mouseDown(tab, { button: 0 });
      await act(async () => fireEvent.click(tab));
    };
    await open(/Usage by Deployment/);
    await screen.findByText(shown.total);
    await open(/Overview/);
    expect(screen.queryByText(shown.total)).not.toBeInTheDocument();
    get.mockClear();

    const icon = document.querySelector(".lucide-rotate-cw");
    await act(async () => fireEvent.click(icon.closest("button")));
    expect(totalsRequests()).toHaveLength(0);

    await open(/Usage by Deployment/);
    await screen.findByText(shown.total);
    const [request] = totalsRequests();
    expect(request?.searchParams.get("refresh")).toBe("true");
  });

  it("says when the totals fail, and keeps the table", async () => {
    respond(() => Promise.reject(new Error("down")));
    render(<DeploymentUsageTable {...RANGE} />);

    expect(
      await screen.findByText("Page totals could not be loaded"),
    ).toBeInTheDocument();
    expect(screen.getByText(/No LLM usage data/)).toBeInTheDocument();
  });
});

describe("DeploymentUsageTable range note", () => {
  const NOTE = /covers up to 30 days/;
  // Local times, as the note names the reader's days.
  const end = new Date(2026, 11, 21, 12);
  const show = async (days, extraMs = 0) => {
    const start = new Date(end - days * 24 * 60 * 60 * 1000 - extraMs);
    respond(() => Promise.resolve({ data: TOTALS }));
    render(
      <DeploymentUsageTable
        {...RANGE}
        startDate={start.toISOString()}
        endDate={end.toISOString()}
      />,
    );
    await screen.findByText(shown.total);
  };

  beforeEach(() => {
    sessionStorage.clear();
    get.mockReset();
  });

  it("names the dates shown when the range is cut", async () => {
    await show(90);
    expect(screen.getByText(NOTE)).toHaveTextContent(
      "Showing 21 Nov 2026 to 21 Dec 2026: this tab covers up to 30 days",
    );
  });

  it("starts just over 30 days, as the server's cut does", async () => {
    await show(30, 1);
    expect(screen.getByText(NOTE)).toBeInTheDocument();
  });

  it("stays away for 30 days", async () => {
    await show(30);
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
  });
});

describe("DeploymentUsageTable rows", () => {
  const usageRequests = (type) =>
    get.mock.calls
      .map(([url]) => new URL(url, "http://x"))
      .filter(
        ({ pathname, searchParams }) =>
          pathname.endsWith("/metrics/workflow-token-usage/") &&
          searchParams.get("deployment_type") === type,
      );
  const open = async (name) => {
    const tab = await screen.findByRole("tab", { name });
    fireEvent.mouseDown(tab, { button: 0 });
    await act(async () => fireEvent.click(tab));
  };
  const refresh = () =>
    act(async () =>
      fireEvent.click(
        document.querySelector(".lucide-rotate-cw").closest("button"),
      ),
    );
  const row = (name) => ({
    data: { deployments: [{ deployment_id: name, deployment_name: name }] },
  });

  beforeEach(() => {
    sessionStorage.clear();
    get.mockReset();
  });

  it("loads every type fresh, once, after a refresh on the overview", async () => {
    respond(() => Promise.resolve({ data: TOTALS }));
    render(
      <MemoryRouter>
        <MetricsDashboard />
      </MemoryRouter>,
    );
    await open(/Usage by Deployment/);
    await open(/ETL Pipelines/);
    await open(/Overview/);
    get.mockClear();
    await refresh();

    await open(/Usage by Deployment/);
    await open(/ETL Pipelines/);
    await open(/API Deployments/);
    for (const type of ["API", "ETL"]) {
      const requests = usageRequests(type);
      expect(requests).toHaveLength(1);
      expect(requests[0].searchParams.get("refresh")).toBe("true");
    }
  });

  it("loads the other types fresh after a refresh on this tab", async () => {
    respond(() => Promise.resolve({ data: TOTALS }));
    render(
      <MemoryRouter>
        <MetricsDashboard />
      </MemoryRouter>,
    );
    await open(/Usage by Deployment/);
    await open(/ETL Pipelines/);
    await open(/API Deployments/);
    get.mockClear();
    await refresh();
    await open(/ETL Pipelines/);

    for (const type of ["API", "ETL"]) {
      const requests = usageRequests(type);
      expect(requests).toHaveLength(1);
      expect(requests[0].searchParams.get("refresh")).toBe("true");
    }
  });

  it("ignores a slow reply for a type no longer shown", async () => {
    let answerApi;
    get.mockImplementation((url) => {
      if (url.includes("deployment_type=API")) {
        return new Promise((resolve) => {
          answerApi = () => resolve(row("api-row"));
        });
      }
      return Promise.resolve(
        url.includes("page-totals") ? { data: TOTALS } : row("etl-row"),
      );
    });
    render(<DeploymentUsageTable {...RANGE} />);
    await open(/ETL Pipelines/);
    expect(await screen.findByText("etl-row")).toBeInTheDocument();

    await act(async () => answerApi());
    expect(screen.getByText("etl-row")).toBeInTheDocument();
    expect(screen.queryByText("api-row")).not.toBeInTheDocument();
  });
});
