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
const TERMINAL_STATES = ["COMPLETED", "FAILED", "CANCELLED"];

// 30s, matching the other two Logs surfaces -- and matching
// `LogsRefreshControls`, whose label is the hardcoded string
// "Auto-refresh (30s)". A faster interval here would put a number on screen
// that the thing doing the polling disagrees with.
const REFRESH_MS = 30000;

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

  const isTerminal = job?.status && TERMINAL_STATES.includes(job.status);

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
      setAlertDetails(handleException(err));
    } finally {
      setLoading(false);
    }
  };

  const refresh = () => {
    fetchJob();
    fetchLines(pagination.current);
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
    fetchJob();
  }, [id]);

  // Back to page 1 whenever the filter or page size changes: the cursor into a
  // filtered set is not the cursor into the unfiltered one, and asking for
  // page 7 of a two-page result returns an empty table.
  useEffect(() => {
    fetchLines(1);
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

  // Turn polling OFF once the job can no longer change, rather than only
  // disabling the switch. `LogsRefreshControls`'s `disabled` greys the control
  // out but does not clear the caller's state, so a run that finishes while
  // auto-refresh is on would otherwise keep re-requesting an unchanging page
  // for as long as the tab stays open.
  useEffect(() => {
    if (isTerminal) {
      setAutoRefresh(false);
    }
  }, [isTerminal]);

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
              allowClear
              placeholder="All levels"
              value={level}
              onChange={(value) => setLevel(value ?? null)}
              options={LEVELS.map((name) => ({ label: name, value: name }))}
              className="agent-kv-log-level-select"
            />
            <LogsRefreshControls
              autoRefresh={autoRefresh}
              setAutoRefresh={setAutoRefresh}
              onRefresh={refresh}
              disabled={!!isTerminal}
            />
          </Flex>
        </Flex>
        {job?.error && (
          <Typography.Paragraph type="danger" className="agent-kv-logs-error">
            {job.error}
          </Typography.Paragraph>
        )}
      </Card>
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
        onChange={(next) => setPagination((prev) => ({ ...prev, ...next }))}
        locale={{
          emptyText: level
            ? `No ${level} or worse lines for this job`
            : // Three different nothings, and the distinction matters to
              // whoever is reading. Only the `kv` extractor writes a log, so a
              // `table` job's log is legitimately empty rather than missing --
              // a reader told "no log lines" would go hunting for a fault that
              // is not there.
              job?.extractor === "table"
              ? "The table extractor does not write an execution log"
              : "No log lines for this job",
        }}
      />
    </div>
  );
};

export { AgentKvJobLogs };
