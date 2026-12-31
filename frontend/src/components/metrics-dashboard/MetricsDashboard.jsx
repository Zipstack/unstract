import dayjs from "dayjs";
import {
  CreditCard,
  FileSearch,
  Gauge,
  MessagesSquare,
  Rocket,
  RotateCw,
  Sparkles,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/shims/antd-button";
import { DatePicker } from "@/components/ui/shims/antd-datetime";
import { Col, Row, Space } from "@/components/ui/shims/antd-layout";
import { Alert } from "@/components/ui/shims/antd-leaves";
import { Tabs } from "@/components/ui/shims/antd-structure";
import { Typography } from "@/components/ui/shims/antd-typography";

import { EmptyPlaceholder } from "../../assets";
import { evictExpiredCache } from "../../helpers/metricsCache";
import {
  NOT_REFRESHED,
  useMetricsOverview,
  useRecentActivity,
  useSubscriptionUsage,
} from "../../hooks/useMetricsData";
import { useSessionStore } from "../../store/session-store";
import { ToolNavBar } from "../navigations/tool-nav-bar/ToolNavBar";
import { DeploymentUsageTable } from "./LLMUsageTable";
import { HITLChart, PagesChart, TrendAnalysisChart } from "./MetricsChart";
import { MetricsSummary } from "./MetricsSummary";
import { RecentActivity } from "./RecentActivity";
import { hasSuperExtract, SuperExtractUsage } from "./SuperExtractUsage";

import "./MetricsDashboard.css";

// Cloud-only: Plan banner with subscription details
let PlanBanner;
try {
  const mod = await import(
    "../../plugins/unstract-subscription/components/PlanBanner.jsx"
  );
  PlanBanner = mod.PlanBanner;
} catch {
  // Plugin unavailable - no banner on OSS
}

// Cloud-only: Subscription usage tab
let SubscriptionUsageTab;
try {
  const mod = await import(
    "../../plugins/unstract-subscription/components/SubscriptionUsageTab.jsx"
  );
  SubscriptionUsageTab = mod.SubscriptionUsageTab;
} catch {
  // Plugin unavailable - no subscription tab on OSS
}

const { RangePicker } = DatePicker;

function DashboardButtons() {
  return (
    <Space>
      <Button
        icon={<FileSearch />}
        type="link"
        onClick={() =>
          window.open(
            "https://docs.unstract.com/unstract/index.html",
            "_blank",
            "noopener,noreferrer",
          )
        }
        className="metrics-header-button"
      >
        Documentation
      </Button>
      <Button
        icon={<MessagesSquare />}
        type="link"
        onClick={() =>
          window.open(
            "https://join-slack.unstract.com/",
            "_blank",
            "noopener,noreferrer",
          )
        }
        className="metrics-header-button"
      >
        Slack Community
      </Button>
    </Space>
  );
}

function MetricsDashboard() {
  const navigate = useNavigate();
  const { sessionDetails } = useSessionStore();
  const orgName = sessionDetails?.orgName;

  // Evict expired cache entries on mount
  useEffect(() => {
    evictExpiredCache();
  }, []);

  // Stabilise "now" to start-of-minute so remounts within the same
  // minute produce identical ISO strings → same cache keys → cache hits.
  const [stableNow] = useState(() => dayjs().startOf("minute"));

  // Date range state (default: last 30 days)
  const [dateRange, setDateRange] = useState(() => [
    stableNow.subtract(30, "day"),
    stableNow,
  ]);
  // What the picker shows: after the first click it has no end date yet. The
  // data stays on the last complete range until the second.
  const [pickedRange, setPickedRange] = useState(dateRange);

  // Fixed 30-day range for activity charts (independent of date picker)
  const chartStart = useMemo(
    () => stableNow.subtract(30, "day").format(),
    [stableNow],
  );
  const chartEnd = useMemo(() => stableNow.format(), [stableNow]);

  // API hooks - pass date range to overview (for summary cards).
  // format() keeps the local UTC offset; toISOString() would shift the range a
  // day back for users ahead of UTC, because the backend takes .date() on it.
  const {
    data: overviewData,
    loading: overviewLoading,
    error: overviewError,
    refetch: refetchOverview,
  } = useMetricsOverview(dateRange[0]?.format(), dateRange[1]?.format());

  // Fixed 30-day data for charts
  const {
    data: chartData,
    loading: chartLoading,
    error: chartError,
    refetch: refetchChart,
  } = useMetricsOverview(chartStart, chartEnd);

  // Recent activity (real-time, no date filter)
  const {
    data: activityData,
    loading: activityLoading,
    error: activityError,
    refetch: refetchActivity,
  } = useRecentActivity(5);

  // Subscription usage (cloud-only, returns null on OSS)
  const {
    data: subscriptionData,
    loading: subscriptionLoading,
    refetch: refetchSubscription,
  } = useSubscriptionUsage();

  // Ref to deployment usage refetch (exposed by DeploymentUsageTable)
  const deploymentRefetchRef = useRef(null);
  const pageTotalsRefreshRef = useRef(NOT_REFRESHED);
  const [usageRefreshRefs] = useState(() => ({
    API: { current: NOT_REFRESHED },
    ETL: { current: NOT_REFRESHED },
    TASK: { current: NOT_REFRESHED },
    WF: { current: NOT_REFRESHED },
  }));
  const superExtractRefetchRef = useRef(null);
  const superExtractRefreshRef = useRef(NOT_REFRESHED);

  // Active tab (controls date picker visibility)
  const [activeTab, setActiveTab] = useState("overview");

  // Handle date range change
  const handleDateChange = useCallback((dates) => {
    setPickedRange(dates);
    if (dates?.[0] && dates[1]) {
      // A picked day arrives as its midnight; the range includes all of it. A
      // preset ends now, and stays as it is: one second longer would put its 30
      // days over the deployment tab's limit.
      let end = dates[1];
      if (end.isSame(end.startOf("day"))) {
        const now = dayjs();
        end = end.endOf("day").isAfter(now) ? now : end.endOf("day");
      }
      setDateRange([dates[0], end]);
    }
  }, []);

  // Closing the calendar after one click drops that click.
  const handlePickerOpenChange = useCallback(
    (open) => {
      if (!open) {
        setPickedRange(dateRange);
      }
    },
    [dateRange],
  );

  // Drops a half-finished pick; the picker's key drops the picker's own copy.
  const handleTabChange = useCallback(
    (key) => {
      setPickedRange(dateRange);
      setActiveTab(key);
    },
    [dateRange],
  );

  // Handle refresh
  const handleRefresh = useCallback(() => {
    refetchOverview();
    refetchChart();
    refetchActivity();
    refetchSubscription();
    // Set here too, for a tab that is closed now.
    pageTotalsRefreshRef.current = { at: Date.now(), pending: true };
    for (const ref of Object.values(usageRefreshRefs)) {
      ref.current = { at: Date.now(), pending: true };
    }
    deploymentRefetchRef.current?.();
    superExtractRefreshRef.current = { at: Date.now(), pending: true };
    superExtractRefetchRef.current?.();
  }, [
    refetchOverview,
    refetchChart,
    refetchActivity,
    refetchSubscription,
    usageRefreshRefs,
  ]);

  // Check if all data sources are empty (no activity at all)
  const isDataLoading = overviewLoading || chartLoading || activityLoading;
  const hasNoData = useMemo(() => {
    if (isDataLoading) {
      return false;
    }
    const hasOverview =
      overviewData?.totals?.some((m) => m.total_value > 0) || false;
    const hasChart = chartData?.daily_trend?.length > 0 || false;
    const hasActivity = activityData?.activity?.length > 0 || false;
    return !hasOverview && !hasChart && !hasActivity;
  }, [isDataLoading, overviewData, chartData, activityData]);

  const tabItems = [
    {
      key: "overview",
      label: (
        <span>
          <Gauge /> Overview
        </span>
      ),
      children: hasNoData ? (
        <div className="metrics-empty-state">
          <EmptyPlaceholder className="metrics-empty-state-icon" />
          <Typography.Title level={4} className="metrics-empty-state-title">
            No activity yet
          </Typography.Title>
          <Typography.Text
            type="secondary"
            className="metrics-empty-state-text"
          >
            Run a workflow or API deployment to see your metrics here.
          </Typography.Text>
          <Space className="metrics-empty-state-actions">
            <Button
              type="primary"
              icon={<Rocket />}
              onClick={() => navigate(`/${orgName}/workflows`)}
            >
              Create Workflow
            </Button>
            <Button onClick={() => navigate(`/${orgName}/tools`)}>
              Open Prompt Studio
            </Button>
          </Space>
        </div>
      ) : (
        <>
          <Row gutter={[16, 16]}>
            <Col xs={24}>
              <MetricsSummary data={overviewData} loading={overviewLoading} />
            </Col>
            <Col xs={24} lg={16}>
              <PagesChart data={chartData} loading={chartLoading} />
            </Col>
            <Col xs={24} lg={8}>
              <RecentActivity data={activityData} loading={activityLoading} />
            </Col>
            <Col xs={24} lg={12}>
              <HITLChart data={chartData} loading={chartLoading} />
            </Col>
            <Col xs={24} lg={12}>
              <TrendAnalysisChart data={chartData} loading={chartLoading} />
            </Col>
          </Row>
        </>
      ),
    },
    {
      key: "llm-usage",
      label: (
        <span>
          <Zap /> Usage by Deployment
        </span>
      ),
      children: (
        <Row gutter={[16, 16]}>
          <Col xs={24}>
            <DeploymentUsageTable
              startDate={dateRange[0]?.toISOString()}
              endDate={dateRange[1]?.toISOString()}
              overviewStart={dateRange[0]?.format()}
              overviewEnd={dateRange[1]?.format()}
              refetchRef={deploymentRefetchRef}
              refreshRef={pageTotalsRefreshRef}
              usageRefreshRefs={usageRefreshRefs}
            />
          </Col>
        </Row>
      ),
    },
  ];

  // Only for organizations that use SuperExtract. It stays while open, so
  // picking an empty range does not close the tab being read.
  if (
    activeTab === "superextract" ||
    hasSuperExtract(overviewData) ||
    hasSuperExtract(chartData)
  ) {
    tabItems.push({
      key: "superextract",
      label: (
        <span>
          <Sparkles /> SuperExtract
        </span>
      ),
      children: (
        <SuperExtractUsage
          startDate={dateRange[0]?.format()}
          endDate={dateRange[1]?.format()}
          refetchRef={superExtractRefetchRef}
          refreshRef={superExtractRefreshRef}
        />
      ),
    });
  }

  // Cloud-only: add subscription usage tab
  if (SubscriptionUsageTab) {
    tabItems.push({
      key: "subscription",
      label: (
        <span>
          <CreditCard /> Subscription
        </span>
      ),
      children: (
        <SubscriptionUsageTab
          data={subscriptionData}
          loading={subscriptionLoading}
          overviewData={overviewData}
          overviewLoading={overviewLoading}
        />
      ),
    });
  }

  return (
    <>
      <ToolNavBar title="Dashboard" CustomButtons={DashboardButtons} />
      <div className="metrics-dashboard">
        <div className="metrics-dashboard-container">
          {PlanBanner && subscriptionData && <PlanBanner />}

          {overviewError && (
            <Alert
              message="Error loading metrics"
              description={overviewError}
              type="error"
              showIcon
              closable
              className="metrics-error"
            />
          )}
          {chartError && (
            <Alert
              message="Error loading the 30-day charts"
              description={chartError}
              type="error"
              showIcon
              closable
              className="metrics-error"
            />
          )}

          {activityError && (
            <Alert
              message="Error loading recent activity"
              description={activityError}
              type="error"
              showIcon
              closable
              className="metrics-error"
            />
          )}

          <Tabs
            items={tabItems}
            activeKey={activeTab}
            onChange={handleTabChange}
            tabBarExtraContent={
              <Space>
                {activeTab !== "subscription" && (
                  <RangePicker
                    key={activeTab}
                    value={pickedRange}
                    onChange={handleDateChange}
                    onOpenChange={handlePickerOpenChange}
                    disabledDate={(current) => current && current > dayjs()}
                    allowClear={false}
                    size="middle"
                    presets={[
                      {
                        label: "Last 7 Days",
                        value: [dayjs().subtract(7, "day"), dayjs()],
                      },
                      {
                        label: "Last 30 Days",
                        value: [dayjs().subtract(30, "day"), dayjs()],
                      },
                      // 90-day preset only for overview (deployment usage capped at 30 days)
                      ...(activeTab === "llm-usage"
                        ? []
                        : [
                            {
                              label: "Last 90 Days",
                              value: [dayjs().subtract(90, "day"), dayjs()],
                            },
                          ]),
                    ]}
                  />
                )}
                <Button icon={<RotateCw />} onClick={handleRefresh} />
              </Space>
            }
          />
        </div>
      </div>
    </>
  );
}

export { MetricsDashboard };
