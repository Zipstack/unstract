import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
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
const setAlertDetails = vi.fn();
vi.mock("../../../store/alert-store", () => ({
  useAlertStore: () => ({ setAlertDetails }),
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

/**
 * The logs route refusing on RETENTION: a 404 carrying `assert_logs_retained`'s
 * `code`. A bare 404 is deliberately not this -- a page past the end and a
 * malformed id both produce one, and those must stay loud.
 */
function replyLogsGone({ job = {} } = {}) {
  get.mockImplementation((url) => {
    if (url.endsWith("/logs/")) {
      return Promise.reject({
        response: {
          status: 404,
          data: { errors: [{ code: "log_not_retained" }] },
        },
      });
    }
    return Promise.resolve({ data: { count: 1, results: [job] } });
  });
}

/**
 * Hold every `/logs/` request open so the test decides the order they land in.
 * Returns the pending list; each entry carries the page and level it was asked
 * for, plus `resolve`/`reject`.
 */
function deferLogs({ job = {} } = {}) {
  const pending = [];
  get.mockImplementation((url, config) => {
    if (url.endsWith("/logs/")) {
      let resolve;
      let reject;
      const promise = new Promise((res, rej) => {
        resolve = res;
        reject = rej;
      });
      pending.push({
        page: config?.params?.page,
        level: config?.params?.level,
        resolve: (lines, count) =>
          resolve({ data: { count: count ?? lines.length, results: lines } }),
        reject,
      });
      return promise;
    }
    return Promise.resolve({ data: { count: 1, results: [job] } });
  });
  return pending;
}

/** A 404 that is NOT retention -- DRF's out-of-range page. */
function replyBarePageNotFound({ job = {} } = {}) {
  get.mockImplementation((url) => {
    if (url.endsWith("/logs/")) {
      return Promise.reject({
        response: {
          status: 404,
          data: { errors: [{ code: "not_found", detail: "Invalid page." }] },
        },
      });
    }
    return Promise.resolve({ data: { count: 1, results: [job] } });
  });
}

/**
 * Flush the effects a state change queued.
 *
 * Needed before any "this stayed off" assertion: `findByText` resolves on the
 * render that shows the new text, and an effect reacting to the same change
 * commits after it -- so a bare assertion read the PREVIOUS render's attribute
 * and passed whether or not the guard under test was there. Mutation testing
 * caught that; a green suite did not.
 */
const settle = () => act(async () => undefined);

/** Open the level picker and take one of its rows. */
function pickLevel(container, name) {
  fireEvent.pointerDown(container.querySelector(".agent-kv-log-level-select"), {
    button: 0,
    pointerType: "mouse",
  });
  fireEvent.click(screen.getByRole("option", { name }));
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
    setAlertDetails.mockReset();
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
     * `height: 100%; overflow: hidden`, so without the bounded container the
     * table grows past the clip and the pager -- a sibling of the scroll box
     * inside `.ant-table-wrapper` -- is clipped with it, which presents as
     * "pagination is missing" rather than as a layout fault.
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
     * Keep the pager visible for a single page: antd's `hideOnSinglePage`
     * defaults to false and the shared DataTable keeps that, so a short log
     * still gets a footer.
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

  it("explains a purged log in the table instead of raising an alert", async () => {
    /**
     * The endpoint 404s a job whose files were purged or whose TTL passed.
     * Treating that as an exception put a red "Failed: This job's log is no
     * longer available." toast next to the table's own message saying the same
     * thing -- two statements about one fact, one of them looking like a
     * breakage.
     */
    replyLogsGone({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
    });
    render(<AgentKvJobLogs />);

    expect(
      await screen.findByText(
        "No log is available for this job: its retention window has passed, or its files were deleted",
      ),
    ).toBeInTheDocument();
    expect(setAlertDetails).not.toHaveBeenCalled();
  });

  it("prefers the table-extractor explanation over the retention one", async () => {
    /**
     * Both are true of a purged `table` job, and only one is the reason there
     * is nothing to read: a table job never writes a log at all. Reporting the
     * purge sent the reader looking for a log that never existed.
     */
    replyLogsGone({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "table" },
    });
    render(<AgentKvJobLogs />);

    expect(
      await screen.findByText(
        "The table extractor does not write an execution log",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/No log is available for this job/)).toBeNull();
  });

  it("still alerts on a real failure", async () => {
    /** Only 404 is retention; a 500 is a fault and has to stay visible. */
    get.mockImplementation((url) => {
      if (url.endsWith("/logs/")) {
        return Promise.reject({ response: { status: 500 } });
      }
      return Promise.resolve({
        data: {
          count: 1,
          results: [{ id: JOB_ID, status: "COMPLETED", extractor: "kv" }],
        },
      });
    });
    render(<AgentKvJobLogs />);

    await waitFor(() => expect(setAlertDetails).toHaveBeenCalled());
    expect(screen.queryByText(/No log is available for this job/)).toBeNull();
  });

  it("turns auto-refresh on by itself for a job that is still running", async () => {
    reply({ job: { id: JOB_ID, status: "RUNNING", extractor: "kv" } });
    render(<AgentKvJobLogs />);

    await waitFor(() =>
      expect(screen.getByRole("switch")).toHaveAttribute(
        "aria-checked",
        "true",
      ),
    );
  });

  it("leaves auto-refresh off for a job that has already finished", async () => {
    reply({ job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" } });
    render(<AgentKvJobLogs />);
    // Wait for the STATUS to land, not just for the first fetch: the job
    // header and the lines are two requests, and asserting on the switch
    // before the status arrived passed whatever the arming rule said.
    await screen.findByText("COMPLETED");
    await settle();

    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "false");
  });

  it("does not switch auto-refresh back on after the reader switches it off", async () => {
    /**
     * The arming is once per job id, and the transition is what tests it: the
     * arming effect re-runs when the STATUS changes, so a job moving
     * PENDING -> RUNNING is the case that would overrule a reader who had just
     * switched it off. A poll that returns the same status does not re-run the
     * effect at all, so refreshing in place proves nothing.
     */
    reply({ job: { id: JOB_ID, status: "PENDING", extractor: "kv" } });
    render(<AgentKvJobLogs />);

    const toggle = screen.getByRole("switch");
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "false");

    reply({ job: { id: JOB_ID, status: "RUNNING", extractor: "kv" } });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await screen.findByText("RUNNING");
    await settle();

    expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  it("clears the level filter through the All levels row", async () => {
    /**
     * `allowClear` is accepted by the Select shim and dropped on the
     * single-select path -- destructured so it cannot reach the DOM, then
     * never rendered -- so a picked level could not be undone except by
     * reloading the page. The row needs a sentinel value of its own: "" is
     * reserved by Radix and the shim reads it as "nothing selected", which
     * shows the placeholder and leaves the filter where it was.
     */
    reply({ job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" } });
    const { container } = render(<AgentKvJobLogs />);
    await screen.findByText("COMPLETED");
    expect(
      container.querySelector(".agent-kv-log-level-select"),
    ).toHaveTextContent("All levels");

    pickLevel(container, "WARN");
    await waitFor(() =>
      expect(logCalls().at(-1)[1]?.params?.level).toBe("WARN"),
    );
    // The level branch of the empty state, which this change moved from first
    // to third. Deleting it outright left the suite green, so a filtered empty
    // log would have read "No log lines for this job" -- "this job logged
    // nothing" rather than "nothing at this level".
    expect(
      await screen.findByText("No WARN or worse lines for this job"),
    ).toBeInTheDocument();

    pickLevel(container, "All levels");
    // Null, not the sentinel: "ALL" is not a level the endpoint knows, and it
    // validates the term rather than ignoring it.
    await waitFor(() => expect(logCalls().at(-1)[1]?.params?.level).toBeNull());
  });

  it("keeps a bare 404 loud, because only retention identifies itself", async () => {
    /**
     * DRF's pagination 404s a page past the end, a malformed id misses the
     * `<uuid:pk>` converter, and an unserved route 404s too. Keying on the
     * status alone reported all three to the reader as deleted files, with the
     * alert suppressed so nothing recorded the real fault.
     */
    replyBarePageNotFound({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
    });
    render(<AgentKvJobLogs />);

    await waitFor(() => expect(setAlertDetails).toHaveBeenCalled());
    expect(screen.queryByText(/No log is available for this job/)).toBeNull();
  });

  it("clears the rows when retention lands after a page has already loaded", async () => {
    /**
     * Every other retention test 404s the FIRST request, so `lines` is already
     * empty and the clearing half of that branch never runs -- a mutation run
     * showed both `setLines([])` and the total reset could be deleted with the
     * suite still green. Without them the reader studies a log that no longer
     * exists: `emptyText` only renders for an empty table, so the retention
     * message would never appear at all.
     */
    reply({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
      lines: [line(1, "a line that is about to expire")],
      count: 120,
    });
    render(<AgentKvJobLogs />);
    await screen.findByText("a line that is about to expire");

    replyLogsGone({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
    });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    expect(
      await screen.findByText(/No log is available for this job/),
    ).toBeInTheDocument();
    expect(screen.queryByText("a line that is about to expire")).toBeNull();
  });

  it("stops asserting retention once a later fetch succeeds", async () => {
    /** The success-path reset, which the same mutation run showed was untested. */
    replyLogsGone({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
    });
    render(<AgentKvJobLogs />);
    await screen.findByText(/No log is available for this job/);

    reply({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
      lines: [],
    });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    expect(
      await screen.findByText("No log lines for this job"),
    ).toBeInTheDocument();
  });

  it("stops polling when the job reaches a terminal state", async () => {
    /**
     * This is now the ONLY thing that ends the 30s double-fetch, because the
     * arming effect turns it on unasked. Nothing failed if it broke: the other
     * auto-refresh tests each assert one settled status and none drives a
     * running job TO terminal.
     */
    reply({ job: { id: JOB_ID, status: "RUNNING", extractor: "kv" } });
    render(<AgentKvJobLogs />);
    const toggle = screen.getByRole("switch");
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));

    reply({ job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" } });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await screen.findByText("COMPLETED");
    await settle();

    expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  it("gives up polling after a run of failures instead of one alert per tick", async () => {
    /**
     * The alert store keys every entry uniquely, so nothing dedups: a failing
     * logs route produced a fresh red toast every 30s for as long as the tab
     * stayed open, on a poll the reader never switched on.
     */
    get.mockImplementation((url) =>
      url.endsWith("/logs/")
        ? Promise.reject({ response: { status: 500 } })
        : Promise.resolve({
            data: {
              count: 1,
              results: [{ id: JOB_ID, status: "RUNNING", extractor: "kv" }],
            },
          }),
    );
    render(<AgentKvJobLogs />);
    const toggle = screen.getByRole("switch");
    await waitFor(() => expect(setAlertDetails).toHaveBeenCalled());

    for (let i = 0; i < 4; i++) {
      fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
      await settle();
    }

    // One alert for the streak, not one per attempt.
    expect(setAlertDetails).toHaveBeenCalledTimes(1);
    expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  it("ignores a slow response that a newer request has superseded", async () => {
    /**
     * Several `fetchLines` are routinely in flight -- the poll, the filter
     * effect and the pager -- and before the request-id guard every resolution
     * wrote rows and the page number unconditionally. So the older response
     * landing last showed rows that disagreed with the level picker, and left a
     * page number the filter could not support, which the next poll then
     * re-requested and got a 404 for.
     */
    const pending = deferLogs({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
    });
    const { container } = render(<AgentKvJobLogs />);
    await waitFor(() => expect(pending.length).toBe(1));

    // The reader filters while the first request is still open.
    pickLevel(container, "ERROR");
    await waitFor(() => expect(pending.length).toBe(2));

    // The NEWER (filtered) response lands first...
    await act(async () => {
      pending[1].resolve([line(9, "an ERROR line")], 1);
    });
    // ...and the stale unfiltered one lands after it.
    await act(async () => {
      pending[0].resolve([line(1, "a stale INFO line")], 120);
    });

    expect(screen.getByText("an ERROR line")).toBeInTheDocument();
    expect(screen.queryByText("a stale INFO line")).toBeNull();
  });

  it("ignores a slow FAILURE that a newer request has superseded", async () => {
    /**
     * The guard has to hold on the reject path too. Without it a late 404 ran
     * `setLines([])` and wiped rows a newer, successful request had already
     * put on screen -- and, having suppressed the alert, said nothing.
     */
    const pending = deferLogs({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
    });
    const { container } = render(<AgentKvJobLogs />);
    await waitFor(() => expect(pending.length).toBe(1));

    pickLevel(container, "WARN");
    await waitFor(() => expect(pending.length).toBe(2));

    await act(async () => {
      pending[1].resolve([line(7, "a WARN line")], 1);
    });
    await act(async () => {
      pending[0].reject({
        response: {
          status: 404,
          data: { errors: [{ code: "log_not_retained" }] },
        },
      });
    });

    expect(screen.getByText("a WARN line")).toBeInTheDocument();
    expect(screen.queryByText(/No log is available for this job/)).toBeNull();
  });

  it("stops polling once the log is out of retention", async () => {
    /** It will not come back, so re-requesting it every 30s is pure noise. */
    reply({ job: { id: JOB_ID, status: "RUNNING", extractor: "kv" } });
    render(<AgentKvJobLogs />);
    const toggle = screen.getByRole("switch");
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));

    replyLogsGone({ job: { id: JOB_ID, status: "RUNNING", extractor: "kv" } });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await screen.findByText(/No log is available for this job/);
    await settle();

    expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  it("drops the retention message when a later failure is something else", async () => {
    /**
     * Two statements about one failure is the confusion the 404 branch was
     * added to remove, so it must not reappear in the other direction: a
     * retention 404 followed by a 500 left the table asserting retention
     * underneath a toast about an unrelated fault.
     */
    replyLogsGone({
      job: { id: JOB_ID, status: "COMPLETED", extractor: "kv" },
    });
    render(<AgentKvJobLogs />);
    await screen.findByText(/No log is available for this job/);

    get.mockImplementation((url) =>
      url.endsWith("/logs/")
        ? Promise.reject({ response: { status: 500 } })
        : Promise.resolve({
            data: {
              count: 1,
              results: [{ id: JOB_ID, status: "COMPLETED", extractor: "kv" }],
            },
          }),
    );
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(setAlertDetails).toHaveBeenCalled());

    expect(screen.queryByText(/No log is available for this job/)).toBeNull();
  });
});
