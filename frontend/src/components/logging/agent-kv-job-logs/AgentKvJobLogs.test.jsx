import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

/**
 * The log viewer for one SuperExtract job.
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
  return { ...actual, useParams: () => params };
});

const JOB_ID = "11111111-2222-3333-4444-555555555555";

// Mutable, because a frozen literal made the arming key UNKILLABLE: no test
// could vary `id`, so nothing could tell `job.id` from the route `id`.
// `vi.mock`'s factory is lazy, so declaring it after JOB_ID is fine.
const params = { id: JOB_ID, type: "AGENT_KV" };
/** Must match the component's own constants. */
const REFRESH_MS = 30000;
const MAX_POLL_FAILURES = 3;

const { AgentKvJobLogs } = await import("./AgentKvJobLogs.jsx");

/**
 * Run a body on fake timers, restoring real ones however it ends. Without
 * `shouldAdvanceTime`, because that auto-advances and races `waitFor`; under
 * these timers use `settle()` and `tick()` and assert synchronously.
 */
async function onFakeTimers(body) {
  vi.useFakeTimers();
  try {
    await body();
  } finally {
    vi.useRealTimers();
  }
}

/** Advance the poll by whole intervals, flushing what each tick queues. */
async function tick(times = 1) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(REFRESH_MS);
    });
  }
}

/** One job row. The extractor is `kv` unless a test is about `table`. */
function kvJob(status = "COMPLETED", extractor = "kv") {
  return { id: JOB_ID, status, extractor };
}

/** The header response shape: the list endpoint filtered to one id. */
function headerOf(job) {
  return { data: { count: 1, results: [job] } };
}

/**
 * The logs route failing with `status` while the header stays healthy -- the
 * ordinary shape of a flaky backend, and the one most of these tests need.
 */
function replyLogsFail(status, jobStatus = "RUNNING") {
  get.mockImplementation((url) =>
    url.endsWith("/logs/")
      ? Promise.reject({ response: { status } })
      : Promise.resolve(headerOf(kvJob(jobStatus))),
  );
}

/** The inverse: the header route failing while the logs route is healthy. */
function replyJobFail(status, lines = []) {
  get.mockImplementation((url) =>
    url.endsWith("/logs/")
      ? Promise.resolve({ data: { count: lines.length, results: lines } })
      : Promise.reject({ response: { status } }),
  );
}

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
 * A request this test will settle by hand. Pushes its controls onto `sink` and
 * returns the promise the component awaits.
 */
function held(sink, extra = {}) {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  sink.push({ ...extra, resolve, reject });
  return promise;
}

/**
 * Hold every `/logs/` request open so the test decides the order they land in.
 * Each pending entry carries the page and level it was asked for.
 */
function deferLogs({ job = {} } = {}) {
  const pending = [];
  get.mockImplementation((url, config) => {
    if (!url.endsWith("/logs/")) {
      return Promise.resolve({ data: { count: 1, results: [job] } });
    }
    const promise = held(pending, {
      page: config?.params?.page,
      level: config?.params?.level,
    });
    const entry = pending.at(-1);
    const settle = entry.resolve;
    entry.resolve = (lines, count) =>
      settle({ data: { count: count ?? lines.length, results: lines } });
    return promise;
  });
  return pending;
}

/**
 * Hold the header request open, so an older row can land after a newer one.
 * `logs` decides what the (immediate) log request returns: rows, or a rejection.
 */
function deferJob({ lines = [], logsReject = null } = {}) {
  const pending = [];
  get.mockImplementation((url) => {
    if (url.endsWith("/logs/")) {
      return logsReject?.()
        ? Promise.reject(logsReject())
        : Promise.resolve({ data: { count: lines.length, results: lines } });
    }
    const promise = held(pending);
    const entry = pending.at(-1);
    const settle = entry.resolve;
    entry.resolve = (job) => settle(headerOf(job));
    return promise;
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

/**
 * Start a log request, then change the level filter while it is still open, so
 * two fetches are in flight. Returns both pendings: `[0]` is the stale
 * unfiltered one, `[1]` the newer filtered one.
 */
async function racingFetches(level = "ERROR") {
  const pending = deferLogs({ job: kvJob("COMPLETED") });
  const rendered = render(<AgentKvJobLogs />);
  await waitFor(() => expect(pending.length).toBe(1));
  pickLevel(rendered.container, level);
  await waitFor(() => expect(pending.length).toBe(2));
  return { ...rendered, pending };
}

/** Load a multi-page log and move the reader to page 2. */
async function onPageTwo() {
  reply({ job: kvJob("COMPLETED"), lines: [line(1, "a line")], count: 120 });
  const rendered = render(<AgentKvJobLogs />);
  await screen.findByText("a line");
  fireEvent.click(screen.getByRole("button", { name: "Page 2" }));
  await waitFor(() =>
    expect(logCalls().some(([, c]) => c?.params?.page === 2)).toBe(true),
  );
  return rendered;
}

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
    params.id = JOB_ID;
    params.type = "AGENT_KV";
  });

  it("reads lines from the session-authenticated route, not the public one", async () => {
    reply({ job: kvJob("RUNNING") });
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
    reply({ job: kvJob("COMPLETED") });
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
      job: kvJob("FAILED"),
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
    reply({ job: kvJob("COMPLETED", "table") });
    render(<AgentKvJobLogs />);

    expect(
      await screen.findByText(
        "The table extractor does not write an execution log",
      ),
    ).toBeInTheDocument();
  });

  it("names a job that ran both extractors and which run wrote each line", async () => {
    reply({
      job: kvJob("RUNNING", "multi"),
      lines: [
        {
          seq: 1,
          event_time: "2026-12-07T05:12:31.020Z",
          level: "INFO",
          stage: "document_processing",
          extractor: "kv",
          message: "Extraction started",
        },
      ],
    });
    render(<AgentKvJobLogs />);

    expect(await screen.findByText("kv + table")).toBeInTheDocument();
    expect(await screen.findByText("Extraction started")).toBeInTheDocument();
    expect(
      screen.getByRole("columnheader", { name: "Extractor" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "kv" })).toBeInTheDocument();
  });

  it("shows no per-line extractor column for a single-extractor job", async () => {
    reply({ job: kvJob("COMPLETED") });
    render(<AgentKvJobLogs />);

    expect(
      await screen.findByText("No log lines for this job"),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("columnheader", { name: "Extractor" }),
    ).toBeNull();
  });

  it("reports an empty kv log as empty", async () => {
    reply({ job: kvJob("COMPLETED") });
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
      job: kvJob("COMPLETED"),
      lines: [line(1, "first page line")],
      count: 120,
    });
    render(<AgentKvJobLogs />);
    await waitFor(() => expect(logCalls().length).toBe(1));

    reply({
      job: kvJob("COMPLETED"),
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
    reply({ job: kvJob("CANCELLED") });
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
      job: kvJob("COMPLETED"),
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
      job: kvJob("COMPLETED"),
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
      job: kvJob("COMPLETED"),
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
      job: kvJob("COMPLETED", "table"),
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
          results: [kvJob("COMPLETED")],
        },
      });
    });
    render(<AgentKvJobLogs />);

    await waitFor(() => expect(setAlertDetails).toHaveBeenCalled());
    expect(screen.queryByText(/No log is available for this job/)).toBeNull();
  });

  it("turns auto-refresh on by itself for a job that is still running", async () => {
    reply({ job: kvJob("RUNNING") });
    render(<AgentKvJobLogs />);

    await waitFor(() =>
      expect(screen.getByRole("switch")).toHaveAttribute(
        "aria-checked",
        "true",
      ),
    );
  });

  it("leaves auto-refresh off for a job that has already finished", async () => {
    reply({ job: kvJob("COMPLETED") });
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
    reply({ job: kvJob("PENDING") });
    render(<AgentKvJobLogs />);

    const toggle = screen.getByRole("switch");
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "false");

    reply({ job: kvJob("RUNNING") });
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
    reply({ job: kvJob("COMPLETED") });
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
      job: kvJob("COMPLETED"),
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
      job: kvJob("COMPLETED"),
      lines: [line(1, "a line that is about to expire")],
      count: 120,
    });
    const { container } = render(<AgentKvJobLogs />);
    await screen.findByText("a line that is about to expire");

    replyLogsGone({
      job: kvJob("COMPLETED"),
    });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    expect(
      await screen.findByText(/No log is available for this job/),
    ).toBeInTheDocument();
    expect(screen.queryByText("a line that is about to expire")).toBeNull();
    // The footer too. Without the total reset the retention message sits beside
    // "1-50 of 120 lines" and three page buttons, and clicking one refetches
    // and 404s again -- the screen contradicting itself twice.
    expect(container.querySelector(".ant-pagination")).toHaveTextContent(
      "of 0 lines",
    );
  });

  it("stops asserting retention once a later fetch succeeds", async () => {
    /** The success-path reset, which the same mutation run showed was untested. */
    replyLogsGone({
      job: kvJob("COMPLETED"),
    });
    render(<AgentKvJobLogs />);
    await screen.findByText(/No log is available for this job/);

    reply({
      job: kvJob("COMPLETED"),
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
    reply({ job: kvJob("RUNNING") });
    render(<AgentKvJobLogs />);
    const toggle = screen.getByRole("switch");
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));

    reply({ job: kvJob("COMPLETED") });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await screen.findByText("COMPLETED");
    await settle();

    expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  it("always reports a failure the reader asked for", async () => {
    /**
     * The budget belongs to the POLL. Charging it to a Refresh click left every
     * click after the first silent -- no toast, no row change, nothing -- while
     * the empty table went on asserting the job had logged nothing. A review
     * found it, and the test that used to live here asserted the silence as
     * correct (one alert for four clicks).
     */
    replyLogsFail(500, "RUNNING");
    render(<AgentKvJobLogs />);
    await waitFor(() => expect(setAlertDetails).toHaveBeenCalledTimes(1));

    for (let i = 0; i < 3; i++) {
      fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
      await settle();
    }

    // One per deliberate action, not one per visit.
    expect(setAlertDetails).toHaveBeenCalledTimes(4);
    // And a reader-initiated fetch clears the budget, so it cannot disarm.
    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "true");
  });

  it("reports a poll streak once, then says so on the card when it gives up", async () => {
    /**
     * The interval's own failures are the ones that accumulate. The notice
     * matters because the switch flipping itself off is indistinguishable from
     * the reader having done it, and the stale rows otherwise read as current.
     */
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      get.mockImplementation((url) =>
        url.endsWith("/logs/")
          ? Promise.reject({ response: { status: 500 } })
          : Promise.resolve({
              data: {
                count: 1,
                results: [kvJob("RUNNING")],
              },
            }),
      );
      render(<AgentKvJobLogs />);
      const toggle = screen.getByRole("switch");
      await waitFor(() =>
        expect(toggle).toHaveAttribute("aria-checked", "true"),
      );
      await waitFor(() => expect(setAlertDetails).toHaveBeenCalledTimes(1));

      // The mount fetch is one the reader asked for, so it alerted and cleared
      // the budget. The ceiling therefore needs MAX_POLL_FAILURES *poll*
      // failures after it -- below that it must stay armed, because a single
      // blip disabling auto-refresh is the over-correction to avoid.
      for (let n = 1; n < MAX_POLL_FAILURES; n++) {
        await tick();
        expect(toggle).toHaveAttribute("aria-checked", "true");
        expect(screen.queryByText(/Auto-refresh stopped/)).toBeNull();
      }

      await tick();

      expect(toggle).toHaveAttribute("aria-checked", "false");
      expect(
        await screen.findByText(/Auto-refresh stopped after repeated failures/),
      ).toBeInTheDocument();
      // One for the reader's own mount, one for the start of the poll streak --
      // and not one per tick.
      expect(setAlertDetails).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("ends a streak on success, so later blips are reported again", async () => {
    /** Nothing tested that a streak ever ENDS; failures accumulated per mount. */
    reply({ job: kvJob("RUNNING") });
    render(<AgentKvJobLogs />);
    await waitFor(() => expect(logCalls().length).toBe(1));

    const fail = () =>
      get.mockImplementation((url) =>
        url.endsWith("/logs/")
          ? Promise.reject({ response: { status: 500 } })
          : Promise.resolve({
              data: {
                count: 1,
                results: [kvJob("RUNNING")],
              },
            }),
      );

    fail();
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(setAlertDetails).toHaveBeenCalledTimes(1));

    reply({ job: kvJob("RUNNING") });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await settle();

    fail();
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(setAlertDetails).toHaveBeenCalledTimes(2));
  });

  it("reports a header-route failure, which sits on the same tick as the lines", async () => {
    /**
     * The budget covers the TICK, not one of its two requests. While only
     * `fetchLines` was counted, a failing header route alongside a healthy log
     * route reset the counter every poll, never hit the ceiling, and alerted
     * forever -- the defect the ceiling exists to prevent.
     */
    replyJobFail(500);
    render(<AgentKvJobLogs />);

    await waitFor(() => expect(setAlertDetails).toHaveBeenCalled());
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
    // The reader filters while the first request is still open.
    const { pending } = await racingFetches("ERROR");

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
    const { pending } = await racingFetches("WARN");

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
    reply({ job: kvJob("RUNNING") });
    render(<AgentKvJobLogs />);
    const toggle = screen.getByRole("switch");
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));

    replyLogsGone({ job: kvJob("RUNNING") });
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
      job: kvJob("COMPLETED"),
    });
    render(<AgentKvJobLogs />);
    await screen.findByText(/No log is available for this job/);

    replyLogsFail(500, "COMPLETED");
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(setAlertDetails).toHaveBeenCalled());

    expect(screen.queryByText(/No log is available for this job/)).toBeNull();
  });

  it("ignores a stale NON-retention failure, and says nothing about it", async () => {
    /**
     * Both deferred tests used a retention 404 as the late failure, so the
     * guard was only ever exercised on the absorbed branch. Moving the check
     * inside that branch left the suite green while a superseded 500 raised a
     * spurious toast, cleared the retention flag over a newer screen, and
     * charged the poll's budget.
     */
    const { pending } = await racingFetches("ERROR");

    await act(async () => {
      pending[1].resolve([line(3, "the newest line")], 1);
    });
    const alertsBefore = setAlertDetails.mock.calls.length;
    await act(async () => {
      pending[0].reject({ response: { status: 500 } });
    });

    expect(screen.getByText("the newest line")).toBeInTheDocument();
    expect(setAlertDetails).toHaveBeenCalledTimes(alertsBefore);
  });

  it("does not let a stale response rewrite the page number or the total", async () => {
    /**
     * The other half of the same guard, and the half the docstring named: the
     * stale response carries its own `current` and its unfiltered `total`, so
     * hoisting the write above the check offered pages the filter cannot
     * support -- which the next fetch then 404s on.
     */
    const { container, pending } = await racingFetches("ERROR");

    await act(async () => {
      pending[1].resolve([line(9, "one filtered line")], 1);
    });
    await act(async () => {
      // The stale, unfiltered page-1 response claiming 120 lines.
      pending[0].resolve([line(1, "stale")], 120);
    });

    expect(container.querySelector(".ant-pagination")).toHaveTextContent(
      "of 1 lines",
    );
  });

  it("leaves the spinner to the newest request", async () => {
    /**
     * The `finally` guard. Clearing it unconditionally let a superseded
     * response drop the spinner while the newer request was still open, so the
     * table rendered "No log lines for this job" for a job that has lines --
     * which reads as an answer rather than as a wait.
     */
    const { pending } = await racingFetches("WARN");

    // The older request settles first; the newer one is still outstanding.
    await act(async () => {
      pending[0].resolve([line(1, "stale")], 1);
    });

    expect(screen.queryByText("No log lines for this job")).toBeNull();

    await act(async () => {
      pending[1].resolve([line(2, "the real line")], 1);
    });
    expect(screen.getByText("the real line")).toBeInTheDocument();
  });

  it("arms auto-refresh for a second job opened after a finished one", async () => {
    /**
     * The arming one-shot is keyed on the job row's id, not the route param,
     * which is one round trip ahead of it. Keyed on the route id, the effect
     * ran on the first frame holding the PREVIOUS job's row: it spent the one
     * arming opportunity on a COMPLETED status and never armed the RUNNING job
     * the reader had just opened.
     */
    reply({ job: kvJob("COMPLETED") });
    const { rerender } = render(<AgentKvJobLogs />);
    await screen.findByText("COMPLETED");
    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "false");

    const SECOND = "99999999-8888-7777-6666-555555555555";
    params.id = SECOND;
    reply({ job: { ...kvJob("RUNNING"), id: SECOND } });
    await act(async () => {
      rerender(<AgentKvJobLogs />);
    });
    await screen.findByText("RUNNING");
    await settle();

    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "true");
  });

  it("ignores a stale header row, so the status cannot come from an older job", async () => {
    /**
     * `job.status` drives `isTerminal` and the arming one-shot, so an older row
     * landing last could disarm a running job -- and, keyed on the row id,
     * re-arm over a reader who had switched it off. `fetchLines` was sequenced
     * and this one was left unguarded.
     */
    const pending = deferJob();
    render(<AgentKvJobLogs />);
    await waitFor(() => expect(pending.length).toBe(1));

    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(pending.length).toBe(2));

    // The newer row lands first, the stale one after it.
    await act(async () => {
      pending[1].resolve(kvJob("RUNNING"));
    });
    await act(async () => {
      pending[0].resolve({
        id: JOB_ID,
        status: "COMPLETED",
        extractor: "table",
      });
    });

    expect(await screen.findByText("RUNNING")).toBeInTheDocument();
    expect(screen.queryByText("COMPLETED")).toBeNull();
  });

  it("reports a header-route failure even when the lines succeed", async () => {
    /**
     * A tick is two requests. While only `fetchLines` was counted, a failing
     * header route beside a healthy log route reset the budget every tick, so
     * the ceiling never fired and it alerted forever.
     */
    replyJobFail(500);
    render(<AgentKvJobLogs />);

    await waitFor(() => expect(setAlertDetails).toHaveBeenCalledTimes(1));
  });

  it("recovers from a page the log has outgrown instead of reporting it", async () => {
    /**
     * DRF 404s a page past the end. "Invalid page." names nothing the reader
     * can act on, and nothing else reset the page, so they were parked on a
     * dead page number watching stale rows.
     */
    reply({
      job: kvJob("COMPLETED"),
      lines: [line(1, "a line")],
      count: 120,
    });
    const { container } = render(<AgentKvJobLogs />);
    await screen.findByText("a line");

    fireEvent.click(screen.getByRole("button", { name: "Page 2" }));
    await waitFor(() =>
      expect(logCalls().some(([, c]) => c?.params?.page === 2)).toBe(true),
    );

    // The log shrank: page 1 is fine, anything past it 404s -- which is what
    // DRF actually does, and what makes the recovery recoverable.
    get.mockImplementation((url, config) => {
      if (!url.endsWith("/logs/")) {
        return Promise.resolve({
          data: {
            count: 1,
            results: [kvJob("COMPLETED")],
          },
        });
      }
      if ((config?.params?.page ?? 1) > 1) {
        return Promise.reject({
          response: {
            status: 404,
            data: { errors: [{ code: "not_found", detail: "Invalid page." }] },
          },
        });
      }
      return Promise.resolve({
        data: { count: 1, results: [line(1, "the first page")] },
      });
    });
    const before = setAlertDetails.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));

    // It re-asks for page 1 rather than telling the reader "Invalid page."
    await waitFor(() => expect(logCalls().at(-1)[1]?.params?.page).toBe(1));
    expect(setAlertDetails).toHaveBeenCalledTimes(before);
    expect(container).toBeTruthy();
  });

  it("re-asks for page 1 after retention, not the page the reader was on", async () => {
    /** Otherwise a later successful refresh 404s on a page that no longer exists. */
    await onPageTwo();

    replyLogsGone({
      job: kvJob("COMPLETED"),
    });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await screen.findByText(/No log is available for this job/);

    reply({
      job: kvJob("COMPLETED"),
      lines: [],
    });
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(logCalls().at(-1)[1]?.params?.page).toBe(1));
  });

  it("reports a fault that changes within a streak, and clears the budget on a reader action", async () => {
    /**
     * Two properties the streak gate has to keep: a 503 then a 500 then a 403
     * are three different things to do about it, and a budget the POLL spent
     * must never silence or disarm the reader.
     */
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const header = headerOf(kvJob("RUNNING"));
      let status = 503;
      get.mockImplementation((url) =>
        url.endsWith("/logs/")
          ? Promise.reject({ response: { status } })
          : Promise.resolve(header),
      );
      render(<AgentKvJobLogs />);
      const toggle = screen.getByRole("switch");
      await waitFor(() =>
        expect(toggle).toHaveAttribute("aria-checked", "true"),
      );
      // The mount fetch is the reader's, so it alerts and clears the budget.
      await waitFor(() => expect(setAlertDetails).toHaveBeenCalledTimes(1));

      // First poll failure: the start of a streak, so it reports.
      await tick();
      expect(setAlertDetails).toHaveBeenCalledTimes(2);

      // Same fault again: suppressed.
      await tick();
      expect(setAlertDetails).toHaveBeenCalledTimes(2);

      // A DIFFERENT fault mid-streak must be reported.
      status = 500;
      await tick();
      expect(setAlertDetails).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("counts only CONSECUTIVE poll failures, and a reader action clears them", async () => {
    /**
     * Three properties at once, each of which survived a mutant on its own:
     * a tick counts as failed when EITHER request fails; a success ends the
     * streak so the same fault is reported again; and a fetch the reader asked
     * for clears the budget, so a streak the poll spent cannot disarm them.
     */
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const header = (status) => ({
        data: { count: 1, results: [{ id: JOB_ID, status, extractor: "kv" }] },
      });
      let linesFail = true;
      let jobFail = false;
      get.mockImplementation((url) => {
        if (url.endsWith("/logs/")) {
          return linesFail
            ? Promise.reject({ response: { status: 503 } })
            : Promise.resolve({ data: { count: 0, results: [] } });
        }
        return jobFail
          ? Promise.reject({ response: { status: 503 } })
          : Promise.resolve(header("RUNNING"));
      });
      render(<AgentKvJobLogs />);
      const toggle = screen.getByRole("switch");
      await waitFor(() =>
        expect(toggle).toHaveAttribute("aria-checked", "true"),
      );
      await waitFor(() => expect(setAlertDetails).toHaveBeenCalledTimes(1));

      // Poll fails: start of a streak, reported.
      await tick();
      expect(setAlertDetails).toHaveBeenCalledTimes(2);

      // A success ENDS the streak.
      linesFail = false;
      await tick();
      expect(setAlertDetails).toHaveBeenCalledTimes(2);

      // The SAME fault recurring is a new streak, so it is reported again.
      linesFail = true;
      await tick();
      expect(setAlertDetails).toHaveBeenCalledTimes(3);

      // Clean tick, so the next failure is the start of a fresh streak rather
      // than a suppressed repeat.
      linesFail = false;
      await tick();
      expect(setAlertDetails).toHaveBeenCalledTimes(3);

      // A tick fails when only the HEADER request fails.
      jobFail = true;
      await tick();
      expect(setAlertDetails).toHaveBeenCalledTimes(4);

      // Two more failing ticks would reach the ceiling -- unless the reader's
      // own action clears the budget, which is the property under test.
      fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
      await settle();
      await tick();
      await tick();
      expect(toggle).toHaveAttribute("aria-checked", "true");
    } finally {
      vi.useRealTimers();
    }
  });

  it("arms from the row's own status, not the route id it arrived with", async () => {
    /**
     * The frame that matters: `id` is already the new job while `job` still
     * holds the previous row. Keyed on the route id, the effect passed its
     * guard on that frame, burned the one arming opportunity on the OLD job's
     * terminal status, and then short-circuited when the real row landed -- so
     * a RUNNING job opened after a finished one never auto-refreshed.
     *
     * Not reachable from the app today: the drill-down is rendered behind
     * `{id ? ... }`, so every in-app route out of one unmounts this component.
     * It is reachable the moment a job-to-job link exists, and the dashboard
     * already builds that URL shape.
     */
    const pending = deferJob();
    const { rerender } = render(<AgentKvJobLogs />);
    await waitFor(() => expect(pending.length).toBe(1));
    await act(async () => {
      pending[0].resolve(kvJob("COMPLETED"));
    });
    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "false");

    // The route moves to a second job; its header request is still open, so
    // this render commits with the FIRST job's row still in state.
    const SECOND = "99999999-8888-7777-6666-555555555555";
    params.id = SECOND;
    await act(async () => {
      rerender(<AgentKvJobLogs />);
    });
    await waitFor(() => expect(pending.length).toBe(2));

    await act(async () => {
      pending[1].resolve({ ...kvJob("RUNNING"), id: SECOND });
    });
    await settle();

    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "true");
  });

  it("ignores a superseded tick, so a stale failure cannot alert over a fresh success", async () => {
    /**
     * Sequencing the two requests was not enough. A tick's log request can fail
     * while it is still the newest -- so the error is captured -- and the tick
     * then waits on its header. By the time that header lands a newer tick may
     * have succeeded, and without a guard on the TICK the old one still raises
     * its alert and moves the failure count. Reported by review as P1.
     */
    let linesFail = true;
    const pending = deferJob({
      lines: [line(1, "fresh")],
      logsReject: () => (linesFail ? { response: { status: 500 } } : null),
    });

    render(<AgentKvJobLogs />);
    await waitFor(() => expect(pending.length).toBe(1));

    // Tick 1: its log request fails NOW, while it is still the newest, so the
    // error is captured. Its header stays open.
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(pending.length).toBe(2));

    // Tick 2: both requests succeed, and it settles first.
    linesFail = false;
    fireEvent.click(screen.getByRole("button", { name: /refresh/i }));
    await waitFor(() => expect(pending.length).toBe(3));
    await act(async () => {
      pending[2].resolve(kvJob("RUNNING"));
    });
    await screen.findByText("fresh");
    const afterFresh = setAlertDetails.mock.calls.length;

    // Tick 1's header lands last, carrying the stale log failure.
    await act(async () => {
      pending[1].resolve(kvJob("RUNNING"));
    });

    expect(setAlertDetails).toHaveBeenCalledTimes(afterFresh);
    expect(screen.getByText("fresh")).toBeInTheDocument();
  });

  it("starts the budget fresh when the reader turns the poll back on", async () => {
    /**
     * After the ceiling disarms it, re-arming kept the exhausted count and the
     * stopped notice: the warning stayed up while polling ran, and the first
     * failure re-stopped it at once. Reported by review as P2.
     */
    await onFakeTimers(async () => {
      replyLogsFail(500, "RUNNING");
      render(<AgentKvJobLogs />);
      const toggle = screen.getByRole("switch");
      await settle();

      // Drive it to the ceiling.
      await tick(MAX_POLL_FAILURES);
      expect(toggle).toHaveAttribute("aria-checked", "false");
      expect(
        screen.getByText(/Auto-refresh stopped after repeated failures/),
      ).toBeInTheDocument();

      // The reader turns it back on: the notice goes and the budget resets.
      fireEvent.click(toggle);
      await settle();
      expect(toggle).toHaveAttribute("aria-checked", "true");
      expect(screen.queryByText(/Auto-refresh stopped/)).toBeNull();

      // One failure must not re-stop it -- the count started over.
      await tick();
      expect(toggle).toHaveAttribute("aria-checked", "true");
    });
  });

  it("counts a failure from every completed poll, even when the header is slower than the interval", async () => {
    /**
     * The tick guard discards superseded ticks. If each header request outlives
     * the 30s interval then every tick is superseded by the next, so no failure
     * was ever counted, the ceiling never fired, and the screen went stale with
     * no warning. Polls no longer overlap. Reported by review as P2.
     */
    await onFakeTimers(async () => {
      const headers = [];
      get.mockImplementation((url) => {
        if (url.endsWith("/logs/")) {
          return Promise.reject({ response: { status: 500 } });
        }
        return held(headers);
      });

      render(<AgentKvJobLogs />);
      const toggle = screen.getByRole("switch");
      // Let the mount's header settle so the job arrives and arms the poll.
      // No `waitFor` here: it polls on real timers and these are fake.
      await settle();
      expect(headers.length).toBe(1);
      await act(async () => {
        headers[0].resolve(headerOf(kvJob("RUNNING")));
      });
      expect(toggle).toHaveAttribute("aria-checked", "true");

      // Each poll's header outlives the interval, so without the in-flight
      // guard the next tick would supersede it and its failure would vanish.
      for (let i = 1; i <= MAX_POLL_FAILURES; i++) {
        await tick();
        expect(headers.length).toBe(i + 1);
        // A second interval elapses while this tick is still outstanding.
        await tick();
        expect(headers.length).toBe(i + 1);
        await act(async () => {
          headers[i].resolve(headerOf(kvJob("RUNNING")));
        });
      }

      expect(toggle).toHaveAttribute("aria-checked", "false");
      expect(
        screen.getByText(/Auto-refresh stopped after repeated failures/),
      ).toBeInTheDocument();
    });
  });

  it("bounds both requests, so a hung one cannot strand the poll or the spinner", async () => {
    /**
     * `useAxiosPrivate` sets no timeout. Without one a request can stay pending
     * forever: the spinner never clears, and because a poll holds the in-flight
     * flag until it settles, every later tick returns early while the switch
     * still reads "on". Reported by review as P2.
     */
    reply({ job: kvJob("RUNNING") });
    render(<AgentKvJobLogs />);
    await waitFor(() => expect(logCalls().length).toBe(1));

    const timeouts = get.mock.calls.map(([, config]) => config?.timeout);
    // Every request, not just the log one.
    expect(timeouts.length).toBeGreaterThanOrEqual(2);
    for (const t of timeouts) {
      expect(t).toBeGreaterThan(0);
      // Under the interval, so a tick cannot outlive its own period.
      expect(t).toBeLessThan(REFRESH_MS);
    }
  });

  it("resumes polling after a failed tick releases the in-flight flag", async () => {
    /**
     * The flag is cleared in a `finally`, so a tick that fails -- as a timed-out
     * request does -- must not block the next one.
     */
    await onFakeTimers(async () => {
      replyLogsFail(500, "RUNNING");
      render(<AgentKvJobLogs />);
      await settle();
      const before = logCalls().length;

      await tick();
      expect(logCalls().length).toBeGreaterThan(before);
      const afterFirst = logCalls().length;

      // A second tick must still run, i.e. the failed one let go of the flag.
      await tick();
      expect(logCalls().length).toBeGreaterThan(afterFirst);
    });
  });
});
