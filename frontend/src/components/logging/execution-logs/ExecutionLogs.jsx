import { ScanText } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { DatePicker } from "@/components/ui/shims/antd-datetime";
import { Tabs } from "@/components/ui/shims/antd-structure";
import {
  ApiDeployments,
  ETLIcon,
  Task,
  Workflows,
} from "../../../assets/index";
import { AgentKvJobLogs } from "../agent-kv-job-logs/AgentKvJobLogs";
import { DetailedLogs } from "../detailed-logs/DetailedLogs";
import { LogsRefreshControls } from "../logs-refresh-controls/LogsRefreshControls";
import { AGENT_KV_TAB, LogsTable } from "../logs-table/LogsTable";
import "./ExecutionLogs.css";
import {
  formattedDateTime,
  formattedDateTimeWithSeconds,
} from "../../../helpers/GetStaticData";
import { useAxiosPrivate } from "../../../hooks/useAxiosPrivate";
import { useBackNavigation } from "../../../hooks/useBackNavigation";
import { useExceptionHandler } from "../../../hooks/useExceptionHandler";
import useRequestUrl from "../../../hooks/useRequestUrl";
import { useAlertStore } from "../../../store/alert-store";
import { useSessionStore } from "../../../store/session-store";
import { ToolNavBar } from "../../navigations/tool-nav-bar/ToolNavBar";

// Agent-KV's own terminal statuses: FAILED/CANCELLED, not the execution
// vocabulary's ERROR/STOPPED. `AgentKVJob.TERMINAL` is the backend's list.
const TERMINAL_JOB_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);

// A key is also the `:type` segment of `logs/:type/:id`: every tab navigates to
// `${activeTab}/${id}` (`LogsTable.jsx`), which is why `TAB_KEYS` below derives
// from this list rather than restating it.
const TABS = [
  { key: "ETL", label: "ETL Executions", Icon: ETLIcon },
  { key: "API", label: "API Executions", Icon: ApiDeployments },
  { key: "WF", label: "Workflow Executions", Icon: Workflows },
  { key: "TASK", label: "Task Executions", Icon: Task },
  { key: AGENT_KV_TAB, label: "Agentic Extraction", Icon: ScanText },
];
const TAB_KEYS = new Set(TABS.map((tab) => tab.key));

function ExecutionLogs() {
  const { RangePicker } = DatePicker;
  const { id, type } = useParams();
  // Seeded from the route, so a drill-down opened directly -- a shared link, or
  // a reload -- highlights the tab it belongs to. Coming from a list the state
  // is already set and survives the navigation; on a cold load there was
  // nothing to carry, so every tab's log page claimed to be ETL, and the back
  // arrow then returned to the ETL list.
  const [activeTab, setActiveTab] = useState(() =>
    TAB_KEYS.has(type) ? type : "ETL",
  );
  const location = useLocation();
  const axiosPrivate = useAxiosPrivate();
  const { sessionDetails } = useSessionStore();
  const { setAlertDetails } = useAlertStore();
  const handleException = useExceptionHandler();
  const navigate = useNavigate();
  const { getUrl } = useRequestUrl();

  const [dataList, setDataList] = useState([]);
  const [loading, setLoading] = useState(true);
  const [pagination, setPagination] = useState({
    current: 1,
    pageSize: 10,
    total: 0,
  });
  const [selectedDateRange, setSelectedDateRange] = useState([]);
  const [datePickerValue, setDatePickerValue] = useState(null);
  const [ordering, setOrdering] = useState(null);
  const [executionIdSearch, setExecutionIdSearch] = useState("");
  const [autoRefresh, setAutoRefresh] = useState(false);
  const autoRefreshIntervalRef = useRef(null);
  const currentPath = location.pathname !== `/${sessionDetails?.orgName}/logs`;

  const handleNavigateBack = useBackNavigation(
    `/${sessionDetails?.orgName}/logs`,
  );

  const items = TABS.map(({ key, label, Icon }) => ({
    key,
    label,
    icon: (
      <Icon className={`log-tab-icon ${activeTab === key ? "active" : ""}`} />
    ),
  }));
  const onChange = (key) => {
    navigate(`/${sessionDetails?.orgName}/logs`);
    setPagination((prev) => ({ ...prev, current: 1 }));
    // Clear the sort as well as the page. The four execution tabs share one
    // column set so a sort carried across them still meant something; the
    // Agentic Extraction tab does not, and its endpoint lists a different set
    // of `ordering_fields`. A term naming a field the new tab does not offer
    // is dropped by DRF and replaced with the default, so the header would
    // keep showing a sort arrow for an order the rows are not in.
    setOrdering(null);
    setActiveTab(key);
  };
  const onOk = (value) => {
    if (value && value.length === 2 && value[0] && value[1]) {
      setSelectedDateRange([value[0]?.toISOString(), value[1]?.toISOString()]);
      setDatePickerValue(value);
    }
  };

  const fetchAgentKvJobs = async (page) => {
    const response = await axiosPrivate.get(getUrl(`/agent-kv/jobs/`), {
      params: {
        page_size: pagination.pageSize,
        page,
        created_at_after: selectedDateRange[0] || null,
        created_at_before: selectedDateRange[1] || null,
        ordering,
        id: executionIdSearch || null,
      },
    });
    setPagination({
      current: page,
      pageSize: pagination?.pageSize,
      total: response?.data?.count,
    });
    setDataList(
      (response?.data?.results ?? []).map((item) => ({
        key: item?.id,
        executedAt: formattedDateTime(item?.created_at),
        executedAtWithSeconds: formattedDateTimeWithSeconds(item?.created_at),
        executionId: item?.id,
        status: item?.status,
        stage: item?.stage,
        isTerminal: TERMINAL_JOB_STATES.has(item?.status),
        extractor: item?.extractor,
        pagesTotal: item?.pages_total,
        apiKeyName: item?.api_key_name,
        // One decimal: the serializer sends full float seconds, and a job that
        // ran for 12.3047619s should not render as that in a table cell.
        executionTime:
          item?.execution_time == null
            ? null
            : Number(item.execution_time.toFixed(1)),
      })),
    );
  };

  const fetchLogs = async (page) => {
    try {
      setLoading(true);
      if (activeTab === AGENT_KV_TAB) {
        await fetchAgentKvJobs(page);
        return;
      }
      const url = getUrl(`/execution/`);
      const response = await axiosPrivate.get(url, {
        params: {
          execution_entity: activeTab,
          page_size: pagination.pageSize,
          page,
          created_at_after: selectedDateRange[0] || null,
          created_at_before: selectedDateRange[1] || null,
          ordering,
          id: executionIdSearch || null,
        },
      });
      setPagination({
        current: page,
        pageSize: pagination?.pageSize,
        total: response?.data?.count, // Total number of records
      });
      const formattedData = response?.data?.results.map((item) => {
        const total = item.total_files || 0;
        const processed =
          (item?.successful_files || 0) + (item?.failed_files || 0);
        const progress = total > 0 ? Math.round((processed / total) * 100) : 0;
        return {
          key: item?.id,
          executedAt: formattedDateTime(item?.created_at),
          executedAtWithSeconds: formattedDateTimeWithSeconds(item?.created_at),
          executionId: item?.id,
          progress,
          processed,
          success: item?.status === "COMPLETED",
          isError: item?.status === "ERROR",
          workflowName: item?.workflow_name,
          pipelineName: item?.pipeline_name || "Pipeline name not found",
          successfulFiles: item?.successful_files,
          failedFiles: item?.failed_files,
          totalFiles: item?.total_files,
          status: item?.status,
          execution_time: item?.execution_time,
        };
      });
      setDataList(formattedData);
    } catch (err) {
      setAlertDetails(handleException(err));
    } finally {
      setLoading(false);
    }
  };

  // `type` comes from the `logs/:type/:id` route. An Agent-KV job is ONE
  // document with a line-by-line log, where an execution is a set of files each
  // with its own; DetailedLogs renders the latter.
  const drillDown =
    type === AGENT_KV_TAB ? <AgentKvJobLogs /> : <DetailedLogs />;

  const logTabs = (
    <Tabs
      activeKey={activeTab}
      items={items}
      onChange={onChange}
      className="log-tab"
    />
  );

  useEffect(() => {
    if (!currentPath) {
      setDataList([]);
      fetchLogs(pagination.current);
    }
  }, [
    activeTab,
    pagination.current,
    pagination.pageSize,
    selectedDateRange,
    ordering,
    executionIdSearch,
    currentPath,
  ]);

  // Auto-refresh interval management
  useEffect(() => {
    if (autoRefreshIntervalRef.current) {
      clearInterval(autoRefreshIntervalRef.current);
      autoRefreshIntervalRef.current = null;
    }

    if (autoRefresh) {
      autoRefreshIntervalRef.current = setInterval(() => {
        fetchLogs(pagination.current);
      }, 30000);
    }

    return () => {
      if (autoRefreshIntervalRef.current) {
        clearInterval(autoRefreshIntervalRef.current);
        autoRefreshIntervalRef.current = null;
      }
    };
  }, [autoRefresh, pagination.current]);

  // Clear auto-refresh when tab changes
  useEffect(() => {
    setAutoRefresh(false);
  }, [activeTab]);

  // Keep the tab in step with the route AFTER mount as well. The initialiser
  // above runs once, and `type` can change without a remount: both log routes
  // render the SAME component at the same position (`useMainAppRoutes.jsx`), so
  // React reconciles it rather than remounting. Without this, going back to a
  // drill-down left the strip highlighting whichever tab was picked last.
  //
  // It resets the page and the sort for the same reason `onChange` does, and
  // that is the load-bearing half: the tabs share one `pagination`/`ordering`,
  // so changing the tab without them left the list asking the new tab for a
  // page number the old one had -- which DRF answers with a 404 once the new
  // tab has fewer rows, so a reader pressing Back twice got an error toast over
  // an empty list.
  useEffect(() => {
    if (!TAB_KEYS.has(type) || type === activeTab) {
      return;
    }
    setActiveTab(type);
    setPagination((prev) => ({ ...prev, current: 1 }));
    setOrdering(null);
  }, [type, activeTab]);

  return (
    <>
      <ToolNavBar
        title={"Execution Logs"}
        customButtons={logTabs}
        enableSearch={false}
        onNavigateBack={id ? handleNavigateBack : undefined}
      />
      <div className="file-log-layout">
        {id ? (
          drillDown
        ) : (
          <>
            <div className="logs-header">
              <div className="logs-filter-controls">
                <RangePicker
                  showTime={{ format: "YYYY-MM-DDTHH:mm:ssZ[Z]" }}
                  value={datePickerValue}
                  onChange={(value) => {
                    setDatePickerValue(value);
                    setSelectedDateRange(
                      value?.[0] && value?.[1]
                        ? [value[0].toISOString(), value[1].toISOString()]
                        : [],
                    );
                  }}
                  onOk={onOk}
                  className="logs-date-picker"
                  format="YYYY-MM-DD HH:mm:ss"
                />
                <LogsRefreshControls
                  autoRefresh={autoRefresh}
                  setAutoRefresh={setAutoRefresh}
                  onRefresh={() => fetchLogs(pagination.current)}
                />
              </div>
            </div>
            <div className="logs-table-container">
              <LogsTable
                tableData={dataList}
                loading={loading}
                pagination={pagination}
                setPagination={setPagination}
                setOrdering={setOrdering}
                activeTab={activeTab}
                executionIdSearch={executionIdSearch}
                setExecutionIdSearch={setExecutionIdSearch}
              />
            </div>
          </>
        )}
      </div>
    </>
  );
}

export { ExecutionLogs };
