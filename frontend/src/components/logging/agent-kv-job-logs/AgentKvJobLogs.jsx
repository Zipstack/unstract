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

// The "no filter" row needs a value of its own. `allowClear` is accepted by the
// antd Select shim and then ignored on the single-select path -- it is
// destructured so it cannot reach the DOM and never rendered -- so there was no
// way back to all levels but a reload. The sentinel cannot be "": Radix
// reserves the empty string and the shim maps it to "nothing selected", which
// shows the placeholder and leaves the filter where it was.
const ALL_LEVELS = "ALL";
const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

// 30s, matching the other two Logs surfaces -- and matching
// `LogsRefreshControls`, whose label is the hardcoded string
// "Auto-refresh (30s)". A faster interval here would put a number on screen
// that the thing doing the polling disagrees with.
const REFRESH_MS = 30000;

// Three different nothings, and the distinction matters to whoever is reading.
// Only the `kv` extractor writes a log, so a `table` job's log is legitimately
// empty rather than missing -- a reader told "no log lines" would go hunting
// for a fault that is not there.
function emptyLogText(level, extractor, unavailable) {
  // Ahead of `unavailable`: a `table` job is the one case where we know no log
  // was ever written, so that reads better than its retention state. Both are
  // true of a purged table job, and reporting the purge sent a reader looking
  // for a log that never existed.
  if (extractor === "table") {
    return "The table extractor does not write an execution log";
  }
  // Deliberately not "no longer available", which asserts the log once
  // existed. `files_purged` records that the files were destroyed on purpose;
  // it says nothing about whether this job ever had a log, and a job older
  // than the log feature never did.
  if (unavailable) {
    return "This job's files have been removed, and its execution log with them";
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
  // Which job id auto-refresh has already been armed for, so a reader who
  // switches it off is not overridden on the next poll.
  const armedForRef = useRef(null);
  const [logUnavailable, setLogUnavailable] = useState(false);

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
    try {
      setLoading(true);
      const response = await axiosPrivate.get(
        getUrl(`/agent-kv/jobs/${id}/logs/`),
        { params: { page, page_size: pagination.pageSize, level } },
      );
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
      // A 404 here is retention, not a fault: the endpoint refuses a job whose
      // files were purged or whose TTL has passed. The table says so in its
      // empty state, so raising an alert as well put a red "Failed" toast next
      // to a message explaining the very same thing.
      if (err?.response?.status === 404) {
        setLogUnavailable(true);
        setLines([]);
        setPagination((prev) => ({ ...prev, total: 0 }));
      } else {
        setAlertDetails(handleException(err));
      }
    } finally {
      setLoading(false);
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

  // Asking for page 7 of a two-page result returns an empty table, so a filter
  // or page-size change restarts at page 1.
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

  // Turn auto-refresh on by itself for a job that is still running, which is
  // what someone opening a running job wants and what the feature was
  // announced as doing. Armed ONCE per job id: re-arming on later polls would
  // switch it back on under a reader who had just switched it off.
  useEffect(() => {
    if (!job?.status || armedForRef.current === id) {
      return;
    }
    armedForRef.current = id;
    if (!TERMINAL_STATES.has(job.status)) {
      setAutoRefresh(true);
    }
  }, [id, job?.status]);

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
