import dayjs from "dayjs";
import { CircleCheck, CircleX, Info } from "lucide-react";
import PropTypes from "prop-types";
import { useCallback, useEffect, useState } from "react";
import { Alert, Empty, Spin, Tag } from "@/components/ui/shims/antd-leaves";
import { Tooltip } from "@/components/ui/shims/antd-overlays";
import { Card, Table, Tabs } from "@/components/ui/shims/antd-structure";
import { Text } from "@/components/ui/shims/antd-typography";

import { ApiDeployments, ETLIcon, Task, Workflows } from "../../assets/index";
import { useDeploymentUsage, usePageTotals } from "../../hooks/useMetricsData";

import "./MetricsDashboard.css";

/**
 * Format large numbers with K/M/B suffixes.
 * Shows full value on hover via Tooltip.
 */
function formatCompactNumber(value) {
  const num = value || 0;
  if (num >= 1_000_000_000) {
    return `${(num / 1_000_000_000).toFixed(1)}B`;
  }
  if (num >= 1_000_000) {
    return `${(num / 1_000_000).toFixed(1)}M`;
  }
  if (num >= 10_000) {
    return `${(num / 1_000).toFixed(1)}K`;
  }
  return num.toLocaleString();
}

const columns = [
  {
    title: "Deployment",
    dataIndex: "deployment_name",
    key: "deployment_name",
    ellipsis: true,
    render: (text) => <Text strong>{text}</Text>,
  },
  {
    title: (
      <span>
        Tokens{" "}
        <Tooltip title="Total LLM tokens consumed by this deployment">
          <Info className="llm-usage-info-icon" />
        </Tooltip>
      </span>
    ),
    dataIndex: "total_tokens",
    key: "total_tokens",
    sorter: (a, b) => a.total_tokens - b.total_tokens,
    defaultSortOrder: "descend",
    render: (value) => (
      <Tooltip title={(value || 0).toLocaleString()}>
        <span>{formatCompactNumber(value)}</span>
      </Tooltip>
    ),
    width: 120,
  },
  {
    title: "LLM Calls",
    dataIndex: "call_count",
    key: "call_count",
    sorter: (a, b) => a.call_count - b.call_count,
    render: (value) => (value || 0).toLocaleString(),
    width: 100,
  },
  {
    title: "Executions",
    dataIndex: "execution_count",
    key: "execution_count",
    sorter: (a, b) => a.execution_count - b.execution_count,
    render: (_, record) => {
      const total = record.execution_count || 0;
      const completed = record.completed_executions || 0;
      const failed = record.failed_executions || 0;
      return (
        <Tooltip
          title={`${completed.toLocaleString()} completed, ${failed.toLocaleString()} failed`}
        >
          <span className="execution-compact">
            <span>{total.toLocaleString()}</span>
            {completed > 0 && (
              <span className="execution-success">
                <CircleCheck /> {formatCompactNumber(completed)}
              </span>
            )}
            {failed > 0 && (
              <span className="execution-error">
                <CircleX /> {formatCompactNumber(failed)}
              </span>
            )}
          </span>
        </Tooltip>
      );
    },
    width: 170,
  },
  {
    title: "Pages",
    dataIndex: "total_pages_processed",
    key: "total_pages_processed",
    sorter: (a, b) =>
      (a.total_pages_processed || 0) - (b.total_pages_processed || 0),
    render: (value) => (value || 0).toLocaleString(),
    width: 100,
  },
  {
    title: "Cost",
    dataIndex: "total_cost",
    key: "total_cost",
    sorter: (a, b) => a.total_cost - b.total_cost,
    render: (value) => `$${(value || 0).toFixed(4)}`,
    width: 110,
  },
  {
    title: "Last Run",
    dataIndex: "last_execution_at",
    key: "last_execution_at",
    sorter: (a, b) =>
      (a.last_execution_at || "").localeCompare(b.last_execution_at || ""),
    render: (value) => (value ? value.split("T")[0] : "-"),
    width: 110,
  },
];

const PAGE_TOTALS = [
  { key: "total", label: "Total pages" },
  { key: "deployments", label: "Deployments and workflows" },
  { key: "other", label: "Prompt Studio and other" },
];

const PAGE_TOTALS_HELP =
  "All pages in the selected dates, counted in whole UTC days (hours for 7 " +
  "days or less) like the Overview tab. The Overview tab can lag behind. " +
  "Prompt Studio and other also includes runs that have since been deleted.";

// The server cuts a longer range to its last 30 days (DeploymentUsageQuerySerializer).
const MAX_RANGE_MS = 30 * 24 * 60 * 60 * 1000;

/** Names the dates shown, when they are fewer than the ones picked. */
function rangeNote(startDate, endDate) {
  const end = dayjs(endDate);
  if (!startDate || !endDate || end.diff(startDate) <= MAX_RANGE_MS) {
    return null;
  }
  const [from, to] = [end.subtract(MAX_RANGE_MS), end].map((date) =>
    date.format("D MMM YYYY"),
  );
  return `Showing ${from} to ${to}: this tab covers up to 30 days`;
}

function PageTotals({ data, loading, error }) {
  if (error) {
    return (
      <Text type="secondary" className="page-totals">
        Page totals could not be loaded
      </Text>
    );
  }
  return (
    <div className="page-totals" aria-busy={loading}>
      {PAGE_TOTALS.map(({ key, label }) => (
        <span key={key}>
          <Text type="secondary">{label}: </Text>
          <Text strong>{data?.[key]?.toLocaleString() ?? "-"}</Text>
        </span>
      ))}
      <Tooltip title={PAGE_TOTALS_HELP}>
        <Info className="llm-usage-info-icon" />
      </Tooltip>
    </div>
  );
}

PageTotals.propTypes = {
  data: PropTypes.shape({
    total: PropTypes.number.isRequired,
    deployments: PropTypes.number.isRequired,
    other: PropTypes.number.isRequired,
  }),
  loading: PropTypes.bool,
  error: PropTypes.string,
};

function DeploymentUsageTable({
  startDate = null,
  endDate = null,
  overviewStart = null,
  overviewEnd = null,
  refetchRef = null,
  refreshRef = null,
  usageRefreshRefs = null,
}) {
  const [activeType, setActiveType] = useState("API");
  const note = rangeNote(startDate, endDate);

  const {
    data,
    loading,
    error,
    refetch: refetchUsage,
  } = useDeploymentUsage(
    activeType,
    startDate,
    endDate,
    usageRefreshRefs?.[activeType],
  );
  const { refetch: refetchTotals, ...pageTotals } = usePageTotals(
    overviewStart,
    overviewEnd,
    refreshRef,
  );
  const refetch = useCallback(() => {
    refetchUsage();
    refetchTotals();
  }, [refetchUsage, refetchTotals]);

  // Expose refetch to parent via ref
  useEffect(() => {
    if (refetchRef) {
      refetchRef.current = refetch;
    }
    return () => {
      if (refetchRef) {
        refetchRef.current = null;
      }
    };
  }, [refetch, refetchRef]);

  const handleTabChange = (key) => {
    setActiveType(key);
  };

  const deploymentTabs = [
    {
      key: "API",
      label: "API Deployments",
      icon: (
        <ApiDeployments
          className={`log-tab-icon ${activeType === "API" ? "active" : ""}`}
        />
      ),
    },
    {
      key: "ETL",
      label: "ETL Pipelines",
      icon: (
        <ETLIcon
          className={`log-tab-icon ${activeType === "ETL" ? "active" : ""}`}
        />
      ),
    },
    {
      key: "TASK",
      label: "Task Pipelines",
      icon: (
        <Task
          className={`log-tab-icon ${activeType === "TASK" ? "active" : ""}`}
        />
      ),
    },
    {
      key: "WF",
      label: "Workflows",
      icon: (
        <Workflows
          className={`log-tab-icon ${activeType === "WF" ? "active" : ""}`}
        />
      ),
    },
  ];

  const renderContent = () => {
    if (loading) {
      return (
        <div className="metrics-loading">
          <Spin />
        </div>
      );
    }

    if (error) {
      return (
        <Alert
          message="Failed to load usage data"
          description={error}
          type="error"
          showIcon
          className="llm-usage-error-alert"
        />
      );
    }

    if (!data?.deployments?.length) {
      return <Empty description="No LLM usage data for this period" />;
    }

    return (
      <Table
        dataSource={data.deployments}
        columns={columns}
        rowKey="deployment_id"
        size="middle"
        pagination={false}
        scroll={{ x: 900, y: 400 }}
        className="llm-usage-table"
      />
    );
  };

  return (
    <Card className="metrics-chart-card llm-usage-card">
      <div className="llm-usage-header">
        <Text strong className="llm-usage-title">
          Usage by Deployment
        </Text>
        <PageTotals {...pageTotals} />
        {note && (
          <Text type="secondary" className="llm-usage-range-note">
            {note}
          </Text>
        )}
      </div>
      <Tabs
        items={deploymentTabs}
        activeKey={activeType}
        onChange={handleTabChange}
        size="small"
        className="deployment-type-tabs"
      />
      {renderContent()}
    </Card>
  );
}

DeploymentUsageTable.propTypes = {
  startDate: PropTypes.string,
  endDate: PropTypes.string,
  // The same range with its UTC offset, as the overview takes it.
  overviewStart: PropTypes.string,
  overviewEnd: PropTypes.string,
  refetchRef: PropTypes.shape({ current: PropTypes.func }),
  // The last Refresh, kept by the dashboard for while this tab is closed.
  refreshRef: PropTypes.shape({ current: PropTypes.object }),
  // The same for the table, by deployment type: each type has its own request.
  usageRefreshRefs: PropTypes.objectOf(
    PropTypes.shape({ current: PropTypes.object }),
  ),
};

export { DeploymentUsageTable };
