import { Copy } from "lucide-react";
import PropTypes from "prop-types";
import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { Button } from "@/components/ui/shims/antd-button";
import { Select } from "@/components/ui/shims/antd-inputs";
import { Flex } from "@/components/ui/shims/antd-layout";
import { Card, Table } from "@/components/ui/shims/antd-structure";
import { Typography } from "@/components/ui/shims/antd-typography";

import { formattedDateTimeWithSeconds } from "../../../helpers/GetStaticData";
import { useAxiosPrivate } from "../../../hooks/useAxiosPrivate";
import { useCopyToClipboard } from "../../../hooks/useCopyToClipboard";
import { useExceptionHandler } from "../../../hooks/useExceptionHandler";
import useRequestUrl from "../../../hooks/useRequestUrl";
import { useAlertStore } from "../../../store/alert-store";
import { LogsRefreshControls } from "../logs-refresh-controls/LogsRefreshControls";
import "./AgentKvJobLogs.css";
import { extractorLabel } from "./extractorLabel";

const LEVELS = ["INFO", "WARN", "ERROR"];

// `allowClear` is dropped on the shim's single-select path, so the "no filter"
// row needs a value of its own. Not "": Radix reserves it and the shim reads it
// as "nothing selected".
const ALL_LEVELS = "ALL";

// Consecutive poll failures before auto-refresh gives up; without a ceiling a
// failing route is re-requested for as long as the tab stays open.
const MAX_POLL_FAILURES = 3;

// Bound both requests, just under the poll interval. `useAxiosPrivate` sets no
// timeout, so without this a request can stay pending forever: the spinner
// never clears, and -- since a poll holds `pollInFlightRef` until it settles --
// every later tick returns early while the switch still reads "on". A request
// slower than this is reported as a failure, which is the honest answer: the
// reader learns the route is not responding instead of watching a spinner.
const REQUEST_TIMEOUT_MS = 25000;

// The retention refusal's `code`, from `assert_logs_retained`.
const RETENTION_CODE = "log_not_retained";
const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

// 30s, matching the other two Logs surfaces -- and matching
// `LogsRefreshControls`, whose label is the hardcoded string
// "Auto-refresh (30s)". A faster interval here would put a number on screen
// that the thing doing the polling disagrees with.
const REFRESH_MS = 30000;

// Four different nothings, and the distinction matters to whoever is reading.
function emptyLogText(level, extractor, unavailable) {
  // Ahead of `unavailable`: a `table` job never writes a log, which is the more
  // useful answer than its retention state when both are true of it.
  if (extractor === "table") {
    return "The table extractor does not write an execution log";
  }
  // Asserts neither that a log once existed nor that anything has been deleted.
  // Both would be false somewhere: a job older than the log feature never had
  // one, and the refusal also fires on a bare `expires_at` with the files still
  // in place, since cleanup runs separately and in capped batches.
  if (unavailable) {
    return "No log is available for this job: its retention window has passed, or its files were deleted";
  }
  if (level) {
    return `No ${level} or worse lines for this job`;
  }
  return "No log lines for this job";
}

const LevelTag = ({ level }) => (
  <Typography.Text className={`agent-kv-log-level agent-kv-log-${level}`}>
    {level}
  </Typography.Text>
);

LevelTag.propTypes = {
  level: PropTypes.string,
};

const AgentKvJobLogs = () => {
  const { id } = useParams();
  const axiosPrivate = useAxiosPrivate();
  const { setAlertDetails } = useAlertStore();
  const handleException = useExceptionHandler();
  const { getUrl } = useRequestUrl();
  const copyToClipboard = useCopyToClipboard();

  const [job, setJob] = useState(null);
  const [lines, setLines] = useState([]);
  const [loading, setLoading] = useState(true);
  const [level, setLevel] = useState(null);
  const [pagination, setPagination] = useState({
    current: 1,
    pageSize: 50,
    total: 0,
  });
  const [autoRefresh, setAutoRefresh] = useState(false);
  const autoRefreshIntervalRef = useRef(null);
  // Which job auto-refresh has been armed for, so a reader who switches it off
  // is not overridden. Keyed on the ROW's id, not the route param: `job` lags
  // `id` by a round trip, so the route param alone would arm off the previous
  // job's status.
  const armedForRef = useRef(null);
  const [logUnavailable, setLogUnavailable] = useState(false);
  // The poll, the filter effect and the pager are routinely in flight together,
  // so only the newest response may touch the screen.
  const requestSeqRef = useRef(0);
  const jobSeqRef = useRef(0);
  // Sequencing the two requests is not enough: a tick resolves when BOTH of
  // its requests settle, so a tick whose log request already failed can land
  // after a newer one succeeded and still write its own alert and failure
  // count. The decision needs the same guard as the writes under it.
  const tickSeqRef = useRef(0);
  // Whether a POLL tick is still outstanding. Without this, a header request
  // slower than the interval means every tick is superseded by the next one,
  // so the guard below discards every failure, the ceiling never fires, and the
  // screen goes stale with no warning.
  const pollInFlightRef = useRef(false);
  // Consecutive POLL failures only; a fetch the reader asked for resets it.
  const pollFailuresRef = useRef(0);
  const [pollingStopped, setPollingStopped] = useState(false);
  const lastFaultRef = useRef(null);

  const isTerminal = !!job?.status && TERMINAL_STATES.has(job.status);

  /**
   * The job row for the header. Returns the error rather than reporting it, so
   * the tick decides once for both requests.
   *
   * Sequenced because `job.status` drives `isTerminal` and the arming
   * one-shot: an older row landing last would disarm a running job.
   */
  const fetchJob = async () => {
    jobSeqRef.current += 1;
    const seq = jobSeqRef.current;
    try {
      // The list endpoint filtered to one id, because there is no session-auth
      // retrieve route: the public `GET /agentic-extract/{id}` needs the
      // caller's Agent-KV key as a bearer token, which a browser session does
      // not have. One row is all this header needs.
      const response = await axiosPrivate.get(getUrl(`/agent-kv/jobs/`), {
        params: { id },
        timeout: REQUEST_TIMEOUT_MS,
      });
      if (jobSeqRef.current !== seq) {
        return null;
      }
      setJob(response?.data?.results?.[0] ?? null);
      return null;
    } catch (err) {
      return jobSeqRef.current === seq ? err : null;
    }
  };

  /**
   * One page of lines. Like `fetchJob`, it reports nothing itself and returns
   * the error, except for the retention refusal, which is a state of the log
   * rather than a fault and belongs in the table.
   */
  const fetchLines = async (page) => {
    requestSeqRef.current += 1;
    const seq = requestSeqRef.current;
    // Every write below is guarded on this: a response that is no longer the
    // newest must not touch the screen, on the success path OR the failure one.
    const stale = () => requestSeqRef.current !== seq;
    try {
      setLoading(true);
      const response = await axiosPrivate.get(
        getUrl(`/agent-kv/jobs/${id}/logs/`),
        {
          params: { page, page_size: pagination.pageSize, level },
          timeout: REQUEST_TIMEOUT_MS,
        },
      );
      if (stale()) {
        return;
      }
      setPagination((prev) => ({
        ...prev,
        current: page,
        total: response?.data?.count ?? 0,
      }));
      setLogUnavailable(false);
      setLines(
        (response?.data?.results ?? []).map((line) => ({
          key: line?.seq,
          seq: line?.seq,
          time: formattedDateTimeWithSeconds(line?.event_time),
          level: line?.level,
          stage: line?.stage,
          extractor: line?.extractor,
          message: line?.message,
        })),
      );
      return null;
    } catch (err) {
      if (stale()) {
        return null;
      }
      // Only the RETENTION refusal is absorbed, and it identifies itself by
      // `code`. This route also 404s a page past the end, a non-UUID id, and
      // an unserved path, none of which mean the data is gone.
      const codes = (err?.response?.data?.errors ?? []).map((e) => e?.code);
      if (err?.response?.status === 404 && codes.includes(RETENTION_CODE)) {
        setLogUnavailable(true);
        setLines([]);
        // The page as well as the total: a later successful refresh would
        // otherwise re-request whatever page the reader was on, which DRF 404s
        // once the log has shrunk -- a loud alert immediately after recovery.
        setPagination((prev) => ({ ...prev, current: 1, total: 0 }));
        // A log out of retention will not come back, so stop re-requesting it,
        // and clear the budget: this is not a fault and must not count toward
        // the ceiling that would then disarm on one unrelated failure.
        setAutoRefresh(false);
        pollFailuresRef.current = 0;
        return null;
      }
      setLogUnavailable(false);
      // The one 404 the reader can be moved past rather than told about: the
      // log was trimmed under them, so the page they are on no longer exists.
      // Reporting "Invalid page." names nothing they can act on, and nothing
      // else resets the page, so they were parked on a dead page number.
      if (
        err?.response?.status === 404 &&
        codes.includes("not_found") &&
        page > 1
      ) {
        // Re-request, not just re-number, or the pager reads 1 over the old
        // page's rows. Page 1 cannot recurse: `page > 1` is false there.
        setPagination((prev) => ({ ...prev, current: 1 }));
        return fetchLines(1);
      }
      return err;
    } finally {
      if (!stale()) {
        setLoading(false);
      }
    }
  };

  /**
   * What a fetch the READER asked for does with a failure: always report it,
   * and clear the poll's budget, so a streak spent by the interval can never
   * silence a deliberate action.
   */
  /**
   * Turning the poll back on is a fresh start. Without this the exhausted
   * count and the stopped notice survived, so the warning stayed up while
   * polling ran and the first failure re-stopped it immediately.
   */
  const armAutoRefresh = (on) => {
    if (on) {
      pollFailuresRef.current = 0;
      lastFaultRef.current = null;
      setPollingStopped(false);
    }
    setAutoRefresh(on);
  };

  const report = (err) => {
    pollFailuresRef.current = 0;
    setPollingStopped(false);
    if (err) {
      setAlertDetails(handleException(err));
    }
  };

  /**
   * One tick: both requests, then one decision about what to tell the reader.
   * A tick counts as failed if either request fails.
   *
   * `polled` separates the poll from the reader. A fetch the reader asked for
   * always reports and clears the budget; only the interval's own failures
   * accumulate and can disarm it.
   */
  const refresh = async (
    page = pagination.current,
    { polled = false } = {},
  ) => {
    // Skip a poll while the previous one is still running, rather than letting
    // them overlap and cancel each other out.
    if (polled && pollInFlightRef.current) {
      return;
    }
    tickSeqRef.current += 1;
    const tick = tickSeqRef.current;
    if (polled) {
      pollInFlightRef.current = true;
    }
    let jobErr;
    let linesErr;
    try {
      [jobErr, linesErr] = await Promise.all([fetchJob(), fetchLines(page)]);
    } finally {
      if (polled) {
        pollInFlightRef.current = false;
      }
    }
    // A superseded tick has nothing to say: the newer one reports its own
    // outcome, and letting this one through re-raised a stale alert and moved
    // a failure count that no longer describes anything.
    if (tickSeqRef.current !== tick) {
      return;
    }
    const err = linesErr ?? jobErr;

    if (!polled) {
      pollFailuresRef.current = 0;
      setPollingStopped(false);
      if (err) {
        setAlertDetails(handleException(err));
      }
      return;
    }
    if (!err) {
      pollFailuresRef.current = 0;
      return;
    }
    pollFailuresRef.current += 1;
    // Report the first failure of a streak, and any CHANGE of fault within it:
    // a 503 then a 500 then a 403 are three different things to do about it,
    // and suppressing the later ones never told the reader to re-authenticate.
    const fault = `${err?.response?.status}:${
      (err?.response?.data?.errors ?? []).map((e) => e?.code).join(",") || ""
    }`;
    if (pollFailuresRef.current <= 1 || fault !== lastFaultRef.current) {
      setAlertDetails(handleException(err));
    }
    lastFaultRef.current = fault;
    if (pollFailuresRef.current >= MAX_POLL_FAILURES) {
      // Say so on the card. The switch flipping itself off is indistinguishable
      // from the reader having done it, and the rows stay on screen looking
      // current while the job keeps writing lines nobody sees.
      setAutoRefresh(false);
      setPollingStopped(true);
    }
  };

  const columns = [
    {
      title: "Time",
      dataIndex: "time",
      key: "time",
      width: 190,
    },
    {
      title: "Level",
      dataIndex: "level",
      key: "level",
      width: 90,
      render: (_, record) => <LevelTag level={record?.level} />,
    },
    {
      title: "Stage",
      dataIndex: "stage",
      key: "stage",
      width: 170,
      // The worker writes "" for a line that belongs to the run rather than to
      // a stage -- "Extraction finished", a dropped output. A dash says that
      // honestly; carrying the previous line's stage down would be a guess.
      render: (_, record) => record?.stage || "-",
    },
    // Only for a job that ran both extractors, whose log interleaves the
    // lines of both runs. On a single-extractor job every row would repeat
    // the extractor already shown in the header.
    ...(job?.extractor === "multi"
      ? [
          {
            title: "Extractor",
            dataIndex: "extractor",
            key: "extractor",
            width: 100,
            render: (_, record) => record?.extractor || "-",
          },
        ]
      : []),
    {
      title: "Message",
      dataIndex: "message",
      key: "message",
    },
  ];

  useEffect(() => {
    void fetchJob().then(report);
  }, [id]);

  // A page past the end does not come back empty -- DRF's pagination raises
  // `NotFound`, so it 404s -- which is why a filter or page-size change
  // restarts at page 1 rather than carrying the old page number over.
  //
  // `pagination.current` is deliberately NOT a dependency: the table's own
  // `onChange` fetches the page the reader picked. Driving the fetch off the
  // state this effect also writes would re-request page 1 on every page change
  // and fight the user for the cursor.
  useEffect(() => {
    void fetchLines(1).then(report);
  }, [id, level, pagination.pageSize]);

  useEffect(() => {
    if (autoRefreshIntervalRef.current) {
      clearInterval(autoRefreshIntervalRef.current);
      autoRefreshIntervalRef.current = null;
    }
    if (autoRefresh) {
      autoRefreshIntervalRef.current = setInterval(() => {
        void refresh(undefined, { polled: true });
      }, REFRESH_MS);
    }
    return () => {
      if (autoRefreshIntervalRef.current) {
        clearInterval(autoRefreshIntervalRef.current);
        autoRefreshIntervalRef.current = null;
      }
    };
  }, [autoRefresh, pagination.current, level]);

  // Stop POLLING a terminal job, but leave the controls usable -- and note that
  // "terminal" is not the same as "done writing". `JobLogReportView` accepts
  // lines for a job in any state on purpose, so that the lines explaining a
  // failure or a cancel still land; a cancelled run's executor is never
  // revoked and keeps reporting. Passing `disabled` to `LogsRefreshControls`
  // would grey out Refresh as well as the switch, so the reader watching a
  // cancelled job would have to reload the page to see why it stopped.
  //
  // Clearing the state is what actually stops the interval: `disabled` greys
  // the switch but does not clear the caller's state, so a run that finished
  // while auto-refresh was on would keep re-requesting for as long as the tab
  // stayed open.
  useEffect(() => {
    if (isTerminal) {
      setAutoRefresh(false);
    }
  }, [isTerminal]);

  // Turn auto-refresh on by itself for a job that is still running. Armed ONCE
  // per job, so a reader who switches it off is not overruled on the next
  // status change.
  useEffect(() => {
    if (!job?.status || armedForRef.current === job.id) {
      return;
    }
    armedForRef.current = job.id;
    if (!TERMINAL_STATES.has(job.status)) {
      setAutoRefresh(true);
    }
  }, [job?.id, job?.status]);

  return (
    <div className="agent-kv-logs-layout">
      <Card className="agent-kv-logs-header" size="small">
        <Flex justify="space-between" align="center" wrap="wrap" gap={12}>
          <Flex gap={24} wrap="wrap" align="center">
            <span>
              <Typography.Text type="secondary">Job ID </Typography.Text>
              <Typography.Text strong>{id}</Typography.Text>
              {/* Not `<Typography.Text copyable>`: the antd shim's prop surface
                  does not carry `copyable`, so it would reach the DOM, React
                  would warn, and no copy control would render. */}
              <Button
                className="agent-kv-copy-btn"
                icon={<Copy />}
                onClick={() => copyToClipboard(id, "Job ID")}
              />
            </span>
            <span>
              <Typography.Text type="secondary">Status </Typography.Text>
              <Typography.Text strong>{job?.status || "-"}</Typography.Text>
            </span>
            <span>
              <Typography.Text type="secondary">Extractor </Typography.Text>
              <Typography.Text strong>
                {extractorLabel(job?.extractor)}
              </Typography.Text>
            </span>
            <span>
              <Typography.Text type="secondary">Pages </Typography.Text>
              <Typography.Text strong>
                {job?.pages_total ?? "-"}
              </Typography.Text>
            </span>
          </Flex>
          <Flex gap={12} align="center">
            <Select
              value={level ?? ALL_LEVELS}
              onChange={(value) =>
                setLevel(value === ALL_LEVELS ? null : value)
              }
              options={[
                { label: "All levels", value: ALL_LEVELS },
                ...LEVELS.map((name) => ({ label: name, value: name })),
              ]}
              className="agent-kv-log-level-select"
            />
            <LogsRefreshControls
              autoRefresh={autoRefresh}
              setAutoRefresh={armAutoRefresh}
              onRefresh={() => {
                void refresh();
              }}
            />
          </Flex>
        </Flex>
        {job?.error && (
          <Typography.Paragraph type="danger" className="agent-kv-logs-error">
            {job.error}
          </Typography.Paragraph>
        )}
        {pollingStopped && (
          <Typography.Paragraph type="warning" className="agent-kv-logs-error">
            Auto-refresh stopped after repeated failures. The lines below may be
            out of date -- press Refresh to retry.
          </Typography.Paragraph>
        )}
      </Card>
      <div className="agent-kv-logs-table-container">
        <Table
          columns={columns}
          dataSource={lines}
          loading={loading}
          bordered
          size="small"
          pagination={{
            ...pagination,
            showTotal: (total, range) =>
              `${range[0]}-${range[1]} of ${total} lines`,
          }}
          onChange={(next) => {
            setPagination((prev) => ({ ...prev, ...next }));
            // Fetch the page the reader picked. Recording it in state is not
            // enough: no effect watches `pagination.current` (see the comment
            // on the fetch effect), so without this the table kept showing the
            // previous page's lines under the new page number -- and on a
            // finished job Refresh could not be used to force it.
            if (next?.current && next.current !== pagination.current) {
              void fetchLines(next.current).then(report);
            }
          }}
          locale={{
            emptyText: emptyLogText(level, job?.extractor, logUnavailable),
          }}
        />
      </div>
    </div>
  );
};

export { AgentKvJobLogs };
