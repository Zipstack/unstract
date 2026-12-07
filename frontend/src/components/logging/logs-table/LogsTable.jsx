import { CircleX, Hourglass, Info, Search } from "lucide-react";
import { Input } from "@/components/ui/shims/antd-inputs";
import { Tooltip } from "@/components/ui/shims/antd-overlays";
import { Table } from "@/components/ui/shims/antd-structure";
import { Typography } from "@/components/ui/shims/antd-typography";
import "./LogsTable.css";
import PropTypes from "prop-types";
import { useNavigate } from "react-router-dom";
import { logsStaticContent } from "../../../helpers/GetStaticData";
import { useSessionStore } from "../../../store/session-store";
import { EmptyState } from "../../widgets/empty-state/EmptyState";

// Search filter dropdown component for execution ID column
const SearchFilterDropdown = ({
  value,
  onChange,
  placeholder = "Search execution ID",
}) => (
  <div className="search-container">
    <Input
      placeholder={placeholder}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="search-input"
    />
  </div>
);

SearchFilterDropdown.propTypes = {
  value: PropTypes.string,
  onChange: PropTypes.func.isRequired,
  placeholder: PropTypes.string,
};

// Search filter icon component
const SearchFilterIcon = ({ isActive }) => (
  <Search className={isActive ? "search-filter-icon-active" : ""} />
);

SearchFilterIcon.propTypes = {
  isActive: PropTypes.bool,
};

// The Agentic Extraction tab's key, shared with ExecutionLogs and used as the
// `:type` segment of the drill-down route (`logs/AGENT_KV/<job_id>`).
const AGENT_KV_TAB = "AGENT_KV";

// A separate column set, not the file columns with different labels. An
// Agent-KV job is ONE document, so "Files Processed", "Successful/Failed files"
// and the queued count have no value to show -- rendering them would print
// `0/0` and `-` in every row and invite the reader to conclude the job did
// nothing. What a job does have is an extractor, a stage and a page count.
const agentKvColumns = ({
  executionIdSearch,
  setExecutionIdSearch,
  navigate,
}) => [
  {
    title: "Executed At",
    dataIndex: "executedAt",
    key: "executedAt",
    showSorterTooltip: { target: "full-header" },
    sorter: true,
    render: (_, record) => (
      <Tooltip title={record.executedAtWithSeconds}>
        <span>{record.executedAt}</span>
      </Tooltip>
    ),
  },
  {
    title: "Job ID",
    dataIndex: "executionId",
    key: "executionId",
    filterDropdown: (
      <SearchFilterDropdown
        placeholder="Search job ID"
        value={executionIdSearch}
        onChange={setExecutionIdSearch}
      />
    ),
    filterIcon: <SearchFilterIcon isActive={!!executionIdSearch} />,
    render: (text) => (
      <Typography.Link
        className="title-name-redirect"
        onClick={() => navigate(`${AGENT_KV_TAB}/${text}`)}
      >
        {text}
      </Typography.Link>
    ),
  },
  {
    title: "API Key",
    dataIndex: "apiKeyName",
    key: "apiKeyName",
    render: (_, record) => (
      <Typography.Text strong>{record?.apiKeyName || "-"}</Typography.Text>
    ),
  },
  {
    title: "Extractor",
    dataIndex: "extractor",
    key: "extractor",
    render: (_, record) => record?.extractor || "-",
  },
  {
    title: "Status",
    dataIndex: "status",
    key: "status",
    render: (_, record) => (
      <span>
        <Typography.Text>{record?.status}</Typography.Text>
        {/* The stage is only interesting while the job is still in one; on a
            terminal row it is the last stage reached, which reads as though
            the job stopped there. */}
        {record?.stage && !record?.isTerminal && (
          <>
            <br />
            <Typography.Text type="secondary" className="p-or-d-typography">
              {record.stage}
            </Typography.Text>
          </>
        )}
      </span>
    ),
  },
  {
    title: "Pages",
    dataIndex: "pagesTotal",
    key: "pagesTotal",
    // `?? "-"`, not `|| "-"`: a genuine zero-page result is a fact worth
    // showing, and `||` would hide it behind the same dash as "not counted".
    render: (_, record) => record?.pagesTotal ?? "-",
  },
  {
    title: "Execution Time",
    // Deliberately NOT sortable, unlike the same column on the other tabs.
    // It is computed from `completed_at - dispatched_at` in the serializer
    // rather than stored, so it is not in the viewset's `ordering_fields`.
    // DRF drops an ordering term naming a field it does not list and falls
    // back to the default -- so a `sorter: true` here would render a sort
    // arrow, send the request, and leave the rows exactly where they were.
    dataIndex: "executionTime",
    key: "executionTime",
    render: (_, record) =>
      record?.executionTime == null ? "-" : `${record.executionTime}s`,
  },
];

const LogsTable = ({
  tableData,
  loading,
  pagination,
  setPagination,
  setOrdering,
  activeTab,
  executionIdSearch,
  setExecutionIdSearch,
}) => {
  const navigate = useNavigate();
  const { sessionDetails } = useSessionStore();
  const isAgentKv = activeTab === AGENT_KV_TAB;
  const executionColumns = [
    {
      title: "Executed At",
      dataIndex: "executedAt",
      key: "executedAt",
      showSorterTooltip: { target: "full-header" },
      sorter: true,
      render: (_, record) => (
        <Tooltip title={record.executedAtWithSeconds}>
          <span>{record.executedAt}</span>
        </Tooltip>
      ),
    },
    {
      title: "Execution ID",
      dataIndex: "executionId",
      key: "executionId",
      filterDropdown: (
        <SearchFilterDropdown
          value={executionIdSearch}
          onChange={setExecutionIdSearch}
        />
      ),
      filterIcon: <SearchFilterIcon isActive={!!executionIdSearch} />,
      render: (text) => (
        <Typography.Link
          className="title-name-redirect"
          onClick={() => navigate(`${activeTab}/${text}`)}
        >
          {text}
        </Typography.Link>
      ),
    },
    {
      title: "Execution Name",
      dataIndex: "pipelineName",
      key: "executionName",
      render: (_, record) =>
        activeTab === "WF" ? (
          <Typography.Text strong>{record?.workflowName}</Typography.Text>
        ) : (
          <>
            <Typography.Text strong>{record?.pipelineName}</Typography.Text>
            <br />
            <Typography.Text type="secondary" className="p-or-d-typography">
              from {record?.workflowName}
            </Typography.Text>
          </>
        ),
    },
    {
      title: "Status",
      dataIndex: "status",
      key: "status",
      render: (_, record) => (
        <span>
          <Tooltip title="Successful files">
            <span className="status-container">
              <Info className="gen-index-success" /> {record?.successfulFiles}
            </span>
          </Tooltip>
          <Tooltip title="Failed files">
            <span className="status-container">
              <CircleX className="gen-index-fail" /> {record?.failedFiles}
            </span>
          </Tooltip>
          <Tooltip title="Queued files">
            {record?.totalFiles -
              (record?.successfulFiles + record?.failedFiles) >
              0 && (
              <span className="status-container">
                <Hourglass className="gen-index-progress" />{" "}
                {record?.totalFiles -
                  (record?.successfulFiles + record?.failedFiles)}
              </span>
            )}
          </Tooltip>
        </span>
      ),
    },
    {
      title: "Files Processed",
      dataIndex: "filesProcessed",
      key: "filesProcessed",
      render: (_, record) => `${record?.processed}/${record?.totalFiles}`,
    },
    {
      title: "Execution Time",
      dataIndex: "executionTime",
      key: "executionTime",
      sorter: true,
      render: (_, record) => record?.execution_time || "-",
    },
  ];

  const columns = isAgentKv
    ? agentKvColumns({ executionIdSearch, setExecutionIdSearch, navigate })
    : executionColumns;

  const handleTableChange = (pagination, _filters, sorter) => {
    setPagination((prev) => {
      return { ...prev, ...pagination };
    });

    if (sorter.order) {
      const fieldMap = {
        executedAt: "created_at",
        executionTime: "execution_time",
      };
      const backendField = fieldMap[sorter.field] || sorter.field;
      const order =
        sorter.order === "ascend" ? backendField : `-${backendField}`;
      setOrdering(order);
      setPagination((prev) => {
        return { ...prev, ...pagination, current: 1 };
      });
    } else {
      setOrdering(null);
    }
  };

  return (
    <Table
      columns={columns}
      dataSource={tableData}
      pagination={{
        ...pagination,
        showSizeChanger: true,
        pageSizeOptions: ["10", "20", "50", "100"],
        showTotal: (total, range) =>
          `${range[0]}-${range[1]} of ${total} ${isAgentKv ? "jobs" : "executions"}`,
      }}
      bordered
      size="small"
      loading={loading}
      onChange={handleTableChange}
      sortDirections={["ascend", "descend", "ascend"]}
      locale={{
        emptyText: isAgentKv ? (
          // No button, and `EmptyState` renders none when `btnText` is absent.
          // Every other tab offers "Add <thing>" because its executions come
          // from something you create in the UI; an Agentic Extraction job is
          // submitted to the API, so there is nothing here to add and a button
          // would send the reader somewhere that cannot produce one.
          //
          // Also note what is NOT read here: `logsStaticContent` has no
          // AGENT_KV entry, so the shared branch below would throw on
          // `.addBtn` of undefined and take the whole tab down with it the
          // first time it rendered empty.
          <EmptyState text="No Agentic Extraction jobs in the selected range" />
        ) : (
          <EmptyState
            text={`Currently you have no ${logsStaticContent[activeTab].addBtn}`}
            btnText={`Add ${logsStaticContent[activeTab].addBtn}`}
            handleClick={() =>
              navigate(
                `/${sessionDetails?.orgName}/${logsStaticContent[activeTab].route}`,
              )
            }
          />
        ),
      }}
    />
  );
};

LogsTable.propTypes = {
  tableData: PropTypes.array,
  loading: PropTypes.bool,
  pagination: PropTypes.object,
  setPagination: PropTypes.func,
  setOrdering: PropTypes.func,
  activeTab: PropTypes.string,
  executionIdSearch: PropTypes.string,
  setExecutionIdSearch: PropTypes.func,
};

export { AGENT_KV_TAB, LogsTable };
