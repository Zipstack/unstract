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

const LEVELS = ["INFO", "WARN", "ERROR"];

// `allowClear` is dropped on the shim's single-select path, so the "no filter"
// row needs a value of its own. Not "": Radix reserves it and the shim reads it
// as "nothing selected".
const ALL_LEVELS = "ALL";

// How many consecutive poll failures before auto-refresh gives up. Without a
// ceiling a logs route that keeps failing produces one alert per tick for as
// long as the tab is open -- the alert store keys every entry uniquely, so
// nothing dedups them -- and re-requests forever.
const MAX_POLL_FAILURES = 3;

// The retention refusal's `code`, from `assert_logs_retained`. A bare 404 is
// ambiguous on this route: a page past the end and an id that is not a UUID
// both produce one, and reading retention off the status alone told the reader
// their files were deleted when neither was true.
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
  // in place -- on self-hosted OSS indefinitely, since TTL cleanup is the
  // operator's to schedule and `AGENT_KV_RESULT_TTL_DAYS` is advisory there
  // (see the agent_kv 0007 migration).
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
  // Which job auto-refresh has already been armed for, so a reader who switches
  // it off is not overridden. Keyed on the row's own id rather than the route
  // param: `job` is one render behind `id`, so on an id change the route param
  // is already the new job while the status still belongs to the old one, and
  // keying on `id` spent the one arming opportunity on the wrong job's status.
  const armedForRef = useRef(null);
  const [logUnavailable, setLogUnavailable] = useState(false);
  // Monotonic id for `fetchLines`. Several calls are routinely in flight -- the
  // poll, the filter effect, and the pager -- and every resolution used to write
  // rows, the page number and the retention flag unconditionally, so a slow
  // response landed on top of a newer one: rows that disagreed with the level
  // picker, and a page number the filter could not support, which the next poll
  // then re-requested and got a 404 for.
  const requestSeqRef = useRef(0);
  const pollFailuresRef = useRef(0);

  const isTerminal = !!job?.status && TERMINAL_STATES.has(job.status);

  const fetchJob = async () => {
    try {
      // The list endpoint filtered to one id, because there is no session-auth
      // retrieve route: the public `GET /agentic-extract/{id}` needs the
      // caller's Agent-KV key as a bearer token, which a browser session does
      // not have. One row is all this header needs.
      const response = await axiosPrivate.get(getUrl(`/agent-kv/jobs/`), {
        params: { id },
      });
      setJob(response?.data?.results?.[0] ?? null);
    } catch (err) {
      setAlertDetails(handleException(err));
    }
  };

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
        { params: { page, page_size: pagination.pageSize, level } },
      );
      if (stale()) {
        return;
      }
      pollFailuresRef.current = 0;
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
          message: line?.message,
        })),
      );
    } catch (err) {
      if (stale()) {
        return;
      }
      // Only the RETENTION refusal is absorbed, and it identifies itself by
      // `code`. Keying on the bare status swallowed three other 404s -- a page
      // past the end, an id that is not a UUID, and the route not being served
      // at all -- and reported each of them to the reader as deleted files,
      // with the alert suppressed so nothing recorded the real fault.
      const retention = (err?.response?.data?.errors ?? []).some(
        (e) => e?.code === RETENTION_CODE,
      );
      if (err?.response?.status === 404 && retention) {
        setLogUnavailable(true);
        setLines([]);
        setPagination((prev) => ({ ...prev, total: 0 }));
        // A log out of retention will not come back, so stop re-requesting it.
        setAutoRefresh(false);
      } else {
        // Clear it: a 404 followed by an unrelated failure left the table
        // asserting retention underneath a toast about something else.
        setLogUnavailable(false);
        pollFailuresRef.current += 1;
        // Alert once per failure streak, not once per tick.
        if (pollFailuresRef.current <= 1) {
          setAlertDetails(handleException(err));
        }
        if (pollFailuresRef.current >= MAX_POLL_FAILURES) {
          setAutoRefresh(false);
        }
      }
    } finally {
      if (!stale()) {
        setLoading(false);
      }
    }
  };

  const refresh = (page = pagination.current) => {
    void fetchJob();
    void fetchLines(page);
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
    {
      title: "Message",
      dataIndex: "message",
      key: "message",
    },
  ];

  useEffect(() => {
    void fetchJob();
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
    void fetchLines(1);
  }, [id, level, pagination.pageSize]);

  useEffect(() => {
    if (autoRefreshIntervalRef.current) {
      clearInterval(autoRefreshIntervalRef.current);
      autoRefreshIntervalRef.current = null;
    }
    if (autoRefresh) {
      autoRefreshIntervalRef.current = setInterval(refresh, REFRESH_MS);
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
              <Typography.Text strong>{job?.extractor || "-"}</Typography.Text>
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
              setAutoRefresh={setAutoRefresh}
              onRefresh={() => refresh()}
            />
          </Flex>
        </Flex>
        {job?.error && (
          <Typography.Paragraph type="danger" className="agent-kv-logs-error">
            {job.error}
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
            showSizeChanger: true,
            pageSizeOptions: ["50", "100", "200"],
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
              void fetchLines(next.current);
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
