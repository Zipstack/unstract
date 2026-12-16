import PropTypes from "prop-types";
import { useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Alert, Empty, Spin } from "@/components/ui/shims/antd-leaves";
import { Card, Segmented, Table } from "@/components/ui/shims/antd-structure";
import { Text } from "@/components/ui/shims/antd-typography";

import { useSuperExtractUsage } from "../../hooks/useMetricsData";
import { extractorLabel } from "../logging/agent-kv-job-logs/extractorLabel";

import "./MetricsDashboard.css";

const formatCount = (value) => (value || 0).toLocaleString();
const formatCost = (value) => `$${(value || 0).toFixed(4)}`;

// What the trend can plot. A measure with several bars stacks them.
const MEASURES = {
  jobs: {
    label: "Jobs",
    format: formatCount,
    bars: [
      { key: "completed", name: "Completed", color: "#1890ff" },
      { key: "failed", name: "Failed", color: "#ff4d4f" },
      { key: "cancelled", name: "Cancelled", color: "#8c8c8c" },
    ],
  },
  pages: {
    label: "Pages",
    format: formatCount,
    bars: [{ key: "pages", name: "Pages", color: "#1890ff" }],
  },
  cost: {
    label: "Cost",
    format: formatCost,
    bars: [{ key: "cost", name: "Cost", color: "#1890ff" }],
  },
};
const NO_USAGE = Object.fromEntries(
  Object.values(MEASURES).flatMap(({ bars }) =>
    bars.map(({ key }) => [key, 0]),
  ),
);
const MEASURE_OPTIONS = Object.entries(MEASURES).map(([value, { label }]) => ({
  value,
  label,
}));

/**
 * Whether an overview response holds any SuperExtract usage.
 *
 * @param {Object|null} overview - Response of /metrics/overview/
 * @return {boolean}
 */
function hasSuperExtract(overview) {
  return Boolean(
    overview?.totals?.some(
      (m) => m.metric_name.startsWith("superextract_") && m.total_value > 0,
    ),
  );
}

/**
 * The trend with empty periods added, so a gap in usage shows as a gap.
 *
 * Periods are UTC days, or months for ranges over 90 days.
 *
 * @param {Object} usage - Response of /metrics/superextract/
 * @return {Array} One entry per period, oldest first, keyed by `period`
 */
function fillTrend(usage) {
  const monthly = usage.source === "monthly";
  const toPeriod = (date) => date.slice(0, monthly ? 7 : 10);
  const stored = new Map(
    usage.daily_trend.map((row) => [toPeriod(row.date), row]),
  );
  const periods = [...stored.keys()].sort((a, b) => a.localeCompare(b));
  if (!periods.length) {
    return [];
  }

  // Monthly rows cover whole months, so a partly selected first month is absent
  // from the totals; start at the first stored month instead of showing it as 0.
  const start = toPeriod(usage.start_date);
  const first = monthly || periods[0] < start ? periods[0] : start;
  const end = toPeriod(usage.end_date);
  const last = periods.at(-1) > end ? periods.at(-1) : end;

  const filled = [];
  const cursor = new Date(monthly ? `${first}-01` : first);
  let period = first;
  while (period <= last) {
    filled.push({ ...NO_USAGE, ...stored.get(period), period });
    if (monthly) {
      cursor.setUTCMonth(cursor.getUTCMonth() + 1);
    } else {
      cursor.setUTCDate(cursor.getUTCDate() + 1);
    }
    period = toPeriod(cursor.toISOString());
  }
  return filled;
}

/**
 * @param {string} period - "YYYY-MM-DD", or "YYYY-MM" for a month
 * @return {string} Axis label, such as "Nov 18" or "Nov 2026"
 */
function formatPeriod(period) {
  const options =
    period.length === 7
      ? { month: "short", year: "numeric" }
      : { month: "short", day: "numeric" };
  return new Date(period).toLocaleDateString("en-US", {
    ...options,
    timeZone: "UTC",
  });
}

/**
 * The whole months a range over 90 days covers, as axis labels.
 *
 * A stored month counts when its first day is in the range.
 *
 * @param {Object} usage - Response of /metrics/superextract/
 * @return {string[]} First and last month
 */
function coveredMonths(usage) {
  const first = new Date(usage.start_date.slice(0, 10));
  if (first.getUTCDate() > 1) {
    first.setUTCMonth(first.getUTCMonth() + 1, 1);
  }
  return [first.toISOString(), usage.end_date].map((date) =>
    formatPeriod(date.slice(0, 7)),
  );
}

function TrendTooltip({ active, payload, label, format }) {
  if (!active || !payload?.length) {
    return null;
  }
  return (
    <div className="metrics-chart-tooltip">
      <p className="tooltip-label">{formatPeriod(label)}</p>
      {payload.map((entry) => (
        <p key={entry.dataKey}>
          {entry.name}: {format(entry.value)}
        </p>
      ))}
    </div>
  );
}

TrendTooltip.propTypes = {
  active: PropTypes.bool,
  payload: PropTypes.array,
  label: PropTypes.string,
  format: PropTypes.func.isRequired,
};

function UsageTrend({ usage, measure, onMeasureChange }) {
  const trend = useMemo(() => fillTrend(usage), [usage]);
  const { bars, format } = MEASURES[measure];

  return (
    <Card
      title="Trend"
      extra={
        <Segmented
          options={MEASURE_OPTIONS}
          value={measure}
          onChange={onMeasureChange}
          data-testid="superextract-trend-measure"
        />
      }
      className="metrics-chart-card chart-card"
    >
      <div className="chart-container">
        <ResponsiveContainer width="100%" height={280}>
          <BarChart
            data={trend}
            margin={{ top: 5, right: 30, left: 10, bottom: 5 }}
          >
            <CartesianGrid
              strokeDasharray="3 3"
              vertical={false}
              stroke="#f0f0f0"
            />
            <XAxis
              dataKey="period"
              tickFormatter={formatPeriod}
              tick={{ fontSize: 12 }}
              stroke="#8c8c8c"
            />
            <YAxis
              allowDecimals={measure === "cost"}
              tickFormatter={(value) =>
                measure === "cost" ? `$${value}` : formatCount(value)
              }
              tick={{ fontSize: 12 }}
              stroke="#8c8c8c"
              width={60}
            />
            <Tooltip
              content={<TrendTooltip format={format} />}
              cursor={{ fill: "#f5f5f5" }}
            />
            {bars.length > 1 && (
              <Legend
                itemSorter={null}
                formatter={(value) => (
                  <span style={{ color: "#262626" }}>{value}</span>
                )}
              />
            )}
            {bars.map(({ key, name, color }) => (
              <Bar
                key={key}
                dataKey={key}
                name={name}
                fill={color}
                stackId="usage"
                stroke="var(--card)"
                maxBarSize={24}
              />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </Card>
  );
}

const usageShape = PropTypes.shape({
  source: PropTypes.string,
  start_date: PropTypes.string.isRequired,
  end_date: PropTypes.string.isRequired,
  daily_trend: PropTypes.arrayOf(PropTypes.object).isRequired,
});

UsageTrend.propTypes = {
  usage: usageShape.isRequired,
  measure: PropTypes.oneOf(Object.keys(MEASURES)).isRequired,
  onMeasureChange: PropTypes.func.isRequired,
};

const numberColumn = (title, key, render = formatCount) => ({
  title,
  dataIndex: key,
  key,
  render,
  sorter: (a, b) => a[key] - b[key],
  width: 110,
});

const usageColumns = (title, renderName) => [
  {
    title,
    key: "name",
    ellipsis: true,
    render: (_, row) => renderName(row),
  },
  numberColumn("Jobs", "jobs"),
  numberColumn("Completed", "completed"),
  numberColumn("Failed", "failed"),
  numberColumn("Cancelled", "cancelled"),
  numberColumn("Pages", "pages"),
  numberColumn("Cost", "cost", formatCost),
];

const EXTRACTOR_COLUMNS = usageColumns("Extractor", (row) => (
  <Text strong>{extractorLabel(row.extractor)}</Text>
));
const API_KEY_COLUMNS = usageColumns("API Key", (row) =>
  row.api_key_name ? (
    <Text strong>{row.api_key_name}</Text>
  ) : (
    <Text type="secondary">Deleted keys</Text>
  ),
);

/**
 * SuperExtract usage for the selected range: trend, extractor and API key.
 *
 * @return {JSX.Element} The SuperExtract dashboard tab
 */
function SuperExtractUsage({
  startDate,
  endDate,
  refetchRef = null,
  refreshedAtRef = null,
}) {
  const { data, loading, error, refetch } = useSuperExtractUsage(
    startDate,
    endDate,
    refreshedAtRef,
  );
  // Here, not in the trend, which unmounts while a new range loads.
  const [measure, setMeasure] = useState("jobs");

  // Expose refetch to the dashboard's refresh button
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

  if (loading) {
    return (
      <div className="metrics-loading">
        <Spin size="large" />
      </div>
    );
  }
  if (error) {
    return (
      <Alert
        message="Failed to load SuperExtract usage"
        description={error}
        type="error"
        showIcon
      />
    );
  }
  const monthsNote = data?.source === "monthly" && (
    <Alert
      type="info"
      showIcon
      message={`Showing whole months, ${coveredMonths(data).join(" to ")}`}
      description="Ranges over 90 days are counted by month. A month is included when the range contains its first day."
    />
  );
  if (!data?.totals?.jobs) {
    return (
      <div className="superextract-tab">
        {monthsNote}
        <Empty
          description="No finished SuperExtract jobs in this period"
          className="metrics-empty"
        />
      </div>
    );
  }

  return (
    <div className="superextract-tab">
      {monthsNote}
      <Alert
        type="info"
        showIcon
        message="Do not add these figures to Pages Processed and LLM Usage Cost"
        description="Those totals already include SuperExtract. They can still differ from these figures, which are what each finished job reported: a document read from cache counts its pages here but not there, and a failed job reports only the extractors that finished."
      />
      <UsageTrend usage={data} measure={measure} onMeasureChange={setMeasure} />
      <Card title="By Extractor" className="metrics-chart-card chart-card">
        <Table
          dataSource={data.by_extractor}
          columns={EXTRACTOR_COLUMNS}
          rowKey="extractor"
          size="middle"
          pagination={false}
          scroll={{ x: 800, y: 400 }}
          data-testid="superextract-by-extractor"
        />
      </Card>
      <Card title="By API Key" className="metrics-chart-card chart-card">
        <Table
          dataSource={data.by_api_key}
          columns={API_KEY_COLUMNS}
          rowKey={(row) => row.api_key_id || "deleted"}
          size="middle"
          pagination={false}
          scroll={{ x: 800, y: 400 }}
          data-testid="superextract-by-api-key"
        />
      </Card>
    </div>
  );
}

SuperExtractUsage.propTypes = {
  startDate: PropTypes.string.isRequired,
  endDate: PropTypes.string.isRequired,
  refetchRef: PropTypes.shape({ current: PropTypes.func }),
  refreshedAtRef: PropTypes.shape({ current: PropTypes.number }),
};

export { fillTrend, formatPeriod, hasSuperExtract, SuperExtractUsage };
