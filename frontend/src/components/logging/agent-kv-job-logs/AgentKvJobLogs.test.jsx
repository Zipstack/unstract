import { render, screen, waitFor } from "@testing-library/react";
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

function reply({ job = {}, lines = [] } = {}) {
  get.mockImplementation((url) => {
    if (url.endsWith("/logs/")) {
      return Promise.resolve({ data: { count: lines.length, results: lines } });
    }
    return Promise.resolve({ data: { count: 1, results: [job] } });
  });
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
