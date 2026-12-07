import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

/**
 * The log viewer for one Agentic Extraction job.
 *
 * What these pin is the pair of URLs and the two "nothing to show" cases. The
 * URLs matter because there are TWO log surfaces for the same data: the public
 * `/api/v1/agentic-extract/{id}/logs`, which wants the caller's Agent-KV key as
 * a bearer token, and the session-authenticated `/agent-kv/jobs/{id}/logs/`
 * that this screen must use. A component pointed at the public one renders an
 * identical, entirely plausible empty table — every request 401s and the
 * exception handler shows one alert — so the URL is the assertion.
 */
const get = vi.fn();

vi.mock("../../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => ({ get }),
}));
vi.mock("../../../hooks/useCopyToClipboard", () => ({
  useCopyToClipboard: () => vi.fn(),
}));
vi.mock("../../../hooks/useExceptionHandler", () => ({
  useExceptionHandler: () => (_err, fallback) => ({ content: fallback }),
}));
vi.mock("../../../hooks/useRequestUrl", () => ({
  default: () => ({ getUrl: (path) => `/api/v1/unstract/org_test${path}` }),
}));
vi.mock("../../../store/alert-store", () => ({
  useAlertStore: () => ({ setAlertDetails: vi.fn() }),
}));
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useParams: () => ({ id: JOB_ID, type: "AGENT_KV" }) };
});

const JOB_ID = "11111111-2222-3333-4444-555555555555";

const { AgentKvJobLogs } = await import("./AgentKvJobLogs.jsx");

function reply({ job = {}, lines = [], count = null } = {}) {
  get.mockImplementation((url) => {
    if (url.endsWith("/logs/")) {
      return Promise.resolve({
        data: { count: count ?? lines.length, results: lines },
      });
    }
    return Promise.resolve({ data: { count: 1, results: [job] } });
  });
}

function logCalls() {
  return get.mock.calls.filter(([url]) => url.endsWith("/logs/"));
}

function line(seq, message) {
  return {
    seq,
    event_time: "2026-12-07T05:12:31.020Z",
    level: "INFO",
    stage: "extraction",
    message,
  };
}

describe("AgentKvJobLogs", () => {
  beforeEach(() => {
    get.mockReset();
  });

  it("reads lines from the session-authenticated route, not the public one", async () => {
    reply({ job: { id: JOB_ID, status: "RUNNING", extractor: "kv" } });
    render(<AgentKvJobLogs />);

    await waitFor(() => expect(get).toHaveBeenCalled());
    const urls = get.mock.calls.map(([url]) => url);

    expect(urls).toContain(
      `/api/v1/unstract/org_test/agent-kv/jobs/${JOB_ID}/logs/`,
    );
    // The public surface is key-authenticated; a browser session has no key.
    expect(urls.some((url) => url.includes("agentic-extract"))).toBe(false);
  });

  it("reads the job header from the jobs list filtered to this id", async () => {
    reply({ job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" } });
    render(<AgentKvJobLogs />);

    await waitFor(() =>
      expect(
        get.mock.calls.some(
          ([url, config]) =>
            url === "/api/v1/unstract/org_test/agent-kv/jobs/" &&
            config?.params?.id === JOB_ID,
        ),
      ).toBe(true),
    );
  });

  it("renders a log line's level, stage and message", async () => {
    reply({
      job: { id: JOB_ID, status: "FAILED", extractor: "kv" },
      lines: [
        {
          seq: 42,
          event_time: "2026-12-07T05:12:31.020Z",
          level: "WARN",
          stage: "extraction",
          message: "LLM call failed (status 429); retrying in 2s",
        },
      ],
    });
    render(<AgentKvJobLogs />);

    expect(await screen.findByText("WARN")).toBeInTheDocument();
    expect(await screen.findByText("extraction")).toBeInTheDocument();
    expect(
      await screen.findByText("LLM call failed (status 429); retrying in 2s"),
    ).toBeInTheDocument();
  });

  it("says the table extractor writes no log, rather than reporting no logs", async () => {
    /**
     * Only the `kv` extractor writes a job log. A `table` job's log is
     * legitimately empty, so "No log lines for this job" would send the reader
     * hunting for a fault that is not there.
     */
    reply({ job: { id: JOB_ID, status: "COMPLETED", extractor: "table" } });
    render(<AgentKvJobLogs />);

    expect(
      await screen.findByText(
        "The table extractor does not write an execution log",
      ),
    ).toBeInTheDocument();
  });

  it("reports an empty kv log as empty", async () => {
    reply({ job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" } });
    render(<AgentKvJobLogs />);

    expect(
      await screen.findByText("No log lines for this job"),
    ).toBeInTheDocument();
  });

  it("fetches the page the reader picks, rather than relabelling the old one", async () => {
    /**
     * Recording `pagination.current` is not enough: no effect watches it, so
     * without an explicit fetch the table kept page 1's lines under the new
     * page number -- and on a finished job Refresh was disabled, so there was
     * no way to force it.
     */
    reply({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
      lines: [line(1, "first page line")],
      count: 120,
    });
    render(<AgentKvJobLogs />);
    await waitFor(() => expect(logCalls().length).toBe(1));

    reply({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
      lines: [line(51, "second page line")],
      count: 120,
    });
    // The shared DataTable labels its page buttons `Page N`; it has no antd
    // `title` attribute to select on.
    fireEvent.click(screen.getByRole("button", { name: "Page 2" }));

    await waitFor(() =>
      expect(logCalls().some(([, config]) => config?.params?.page === 2)).toBe(
        true,
      ),
    );
    expect(await screen.findByText("second page line")).toBeInTheDocument();
  });

  it("keeps Refresh usable on a cancelled job", async () => {
    /**
     * `JobLogReportView` accepts lines for a job in ANY state, on purpose, so
     * the lines explaining a cancel still land -- a cancelled run's executor is
     * never revoked and keeps reporting. Disabling Refresh on a terminal status
     * hid exactly those lines behind a page reload.
     */
    reply({ job: { id: JOB_ID, status: "CANCELLED", extractor: "kv" } });
    render(<AgentKvJobLogs />);
    await waitFor(() => expect(logCalls().length).toBe(1));

    const refresh = screen.getByRole("button", { name: /refresh/i });
    expect(refresh).not.toBeDisabled();

    fireEvent.click(refresh);
    await waitFor(() => expect(logCalls().length).toBeGreaterThan(1));
  });

  it("puts the table inside the scrolling container", async () => {
    /**
     * A STRUCTURAL guard, not proof that it scrolls -- jsdom does no layout,
     * so nothing here can observe a scrollbar.
     *
     * It is still worth pinning. The parent `.file-log-layout` is
     * `height: 100%; overflow: hidden`, so a table that is not inside a
     * `flex: 1; min-height: 0` container grows past the clip: no scrollbar,
     * and the pager -- a sibling of the scroll box inside `.ant-table-wrapper`
     * -- is clipped away with it. That is the bug this replaced, and it looks
     * like "pagination is missing" rather than like a layout fault.
     */
    reply({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
      lines: [line(1, "a line")],
    });
    const { container } = render(<AgentKvJobLogs />);
    await screen.findByText("a line");

    const scroller = container.querySelector(".agent-kv-logs-table-container");
    expect(scroller).not.toBeNull();
    expect(scroller.querySelector(".ant-table-wrapper")).not.toBeNull();
  });

  it("shows the pager even when the log fits on one page", async () => {
    /**
     * antd's `hideOnSinglePage` defaults to false and the shared DataTable
     * keeps that, so a short log still gets a footer. Asserted because the
     * reported symptom was a missing pager, and "there is only one page" is
     * the explanation that would make this look fine when it is not.
     */
    reply({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
      lines: [line(1, "only line")],
    });
    const { container } = render(<AgentKvJobLogs />);
    await screen.findByText("only line");

    expect(container.querySelector(".ant-pagination")).not.toBeNull();
  });

  it("surfaces the job's error on the header", async () => {
    reply({
      job: {
        id: JOB_ID,
        status: "FAILED",
        extractor: "kv",
        error: "extraction failed: truncated at the model ceiling",
      },
    });
    render(<AgentKvJobLogs />);

    expect(
      await screen.findByText(
        "extraction failed: truncated at the model ceiling",
      ),
    ).toBeInTheDocument();
  });
});
