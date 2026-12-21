import { useCallback, useEffect, useRef, useState } from "react";

import { getCached, setCache } from "../helpers/metricsCache";
import { useSessionStore } from "../store/session-store";
import { useAxiosPrivate } from "./useAxiosPrivate";

/** The server's reason for a failure, in drf_standardized_errors' shape. */
const errorDetail = (err) => err.response?.data?.errors?.[0]?.detail;

/**
 * The last press of Refresh: `at` is when (ms), and nothing cached before it is
 * used. `pending` is true until one request has skipped the server cache for it.
 */
const NOT_REFRESHED = { at: 0, pending: false };

function takePendingRefresh(refreshRef) {
  const { at, pending } = refreshRef.current;
  refreshRef.current = { at, pending: false };
  return pending;
}

/**
 * Hook for fetching metrics overview (quick stats for a date range).
 * Uses localStorage caching with TTL matching backend.
 *
 * @param {string} startDate - Start date (ISO 8601, optional - defaults to 7 days ago)
 * @param {string} endDate - End date (ISO 8601, optional - defaults to now)
 * @return {Object} { data, loading, error, refetch }
 */
function useMetricsOverview(startDate = null, endDate = null) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const axiosPrivate = useAxiosPrivate();
  const { sessionDetails } = useSessionStore();
  const orgId = sessionDetails?.orgId;
  // Only the newest request may set state: a slow refresh can answer after the
  // range has changed.
  const latest = useRef(0);
  const refreshRef = useRef(NOT_REFRESHED);

  const fetchOverview = useCallback(async () => {
    latest.current += 1;
    const request = latest.current;
    // Guard: don't fetch if orgId is not available
    if (!orgId) {
      setLoading(false);
      return;
    }

    setError(null);
    const cacheParams = { org: orgId, startDate, endDate };

    const cached = getCached("overview", cacheParams, refreshRef.current.at);
    if (cached) {
      setData(cached);
      setLoading(false);
      return;
    }

    setLoading(true);
    const requestedAt = Date.now();

    try {
      const params = new URLSearchParams();
      if (startDate) {
        params.append("start_date", startDate);
      }
      if (endDate) {
        params.append("end_date", endDate);
      }
      if (takePendingRefresh(refreshRef)) {
        params.append("refresh", "true");
      }

      const url = `/api/v1/unstract/${orgId}/metrics/overview/${
        params.toString() ? `?${params}` : ""
      }`;
      const response = await axiosPrivate.get(url);
      setCache("overview", cacheParams, response.data, requestedAt);
      if (request === latest.current) {
        setData(response.data);
      }
    } catch (err) {
      if (request === latest.current) {
        setError(err.response?.data?.message || "Failed to fetch overview");
      }
    } finally {
      if (request === latest.current) {
        setLoading(false);
      }
    }
  }, [axiosPrivate, orgId, startDate, endDate]);

  useEffect(() => {
    if (orgId) {
      fetchOverview();
    } else {
      setData(null);
      setLoading(false);
      setError(null);
    }
  }, [orgId, startDate, endDate]);

  // refetch bypasses cache
  const refetch = useCallback(() => {
    refreshRef.current = { at: Date.now(), pending: true };
    return fetchOverview();
  }, [fetchOverview]);

  return { data, loading, error, refetch };
}

const LOADING = { data: null, loading: true, error: "" };

/**
 * Hook for fetching one metrics endpoint over a date range.
 *
 * Takes the same dates as useMetricsOverview, so both cover the same range.
 *
 * @param {string} endpoint - Path under /metrics/, also the cache name
 * @param {string} failure - Shown when the server gives no reason
 * @param {string} startDate - Start date (ISO 8601)
 * @param {string} endDate - End date (ISO 8601)
 * @param {Object} sharedRefreshRef - The last Refresh, as in NOT_REFRESHED. Kept by
 *   the caller, so it outlives a closed tab.
 * @return {Object} { data, loading, error, refetch }
 */
function useRangeMetrics(
  endpoint,
  failure,
  startDate,
  endDate,
  sharedRefreshRef = null,
) {
  const ownRefreshRef = useRef(NOT_REFRESHED);
  const refreshRef = sharedRefreshRef ?? ownRefreshRef;
  const [state, setState] = useState(LOADING);
  const axiosPrivate = useAxiosPrivate();
  const orgId = useSessionStore().sessionDetails?.orgId;
  const range = [orgId, startDate, endDate].join("|");
  // Only the newest request may set state: ranges can be changed faster than
  // they load.
  const latest = useRef(0);

  const fetchUsage = useCallback(async () => {
    latest.current += 1;
    const request = latest.current;
    if (!orgId || !startDate || !endDate) {
      setState({ range, data: null, loading: false, error: "" });
      return;
    }

    const cacheParams = { org: orgId, startDate, endDate };
    const cached = getCached(endpoint, cacheParams, refreshRef.current.at);
    if (cached) {
      setState({ range, data: cached, loading: false, error: "" });
      return;
    }

    setState({ range, ...LOADING });
    const requestedAt = Date.now();
    try {
      const params = new URLSearchParams({
        start_date: startDate,
        end_date: endDate,
      });
      if (takePendingRefresh(refreshRef)) {
        params.append("refresh", "true");
      }
      const { data } = await axiosPrivate.get(
        `/api/v1/unstract/${orgId}/metrics/${endpoint}/?${params}`,
      );
      setCache(endpoint, cacheParams, data, requestedAt);
      if (request === latest.current) {
        setState({ range, data, loading: false, error: "" });
      }
    } catch (err) {
      if (request === latest.current) {
        setState({
          range,
          data: null,
          loading: false,
          error: errorDetail(err) || failure,
        });
      }
    }
  }, [
    axiosPrivate,
    endpoint,
    failure,
    orgId,
    startDate,
    endDate,
    range,
    refreshRef,
  ]);

  useEffect(() => {
    fetchUsage();
  }, [fetchUsage]);

  const refetch = useCallback(() => {
    refreshRef.current = { at: Date.now(), pending: true };
    return fetchUsage();
  }, [fetchUsage, refreshRef]);

  // Until the new range starts loading, the state still holds the last one's.
  const current = state.range === range ? state : LOADING;
  return {
    data: current.data,
    loading: current.loading,
    error: current.error,
    refetch,
  };
}

/**
 * SuperExtract usage by extractor, API key and day (or month, over 90 days).
 * See useRangeMetrics.
 */
const useSuperExtractUsage = (startDate, endDate, sharedRefreshRef) =>
  useRangeMetrics(
    "superextract",
    "Failed to fetch SuperExtract usage",
    startDate,
    endDate,
    sharedRefreshRef,
  );

/** Pages from workflow runs and from Prompt Studio. See useRangeMetrics. */
const usePageTotals = (startDate, endDate) =>
  useRangeMetrics(
    "page-totals",
    "Failed to fetch page totals",
    startDate,
    endDate,
  );

/**
 * Hook for fetching recent processing activity.
 * Real-time data - no caching.
 *
 * @param {number} limit - Maximum records to return (default 10)
 * @return {Object} { data, loading, error, refetch }
 */
function useRecentActivity(limit = 10) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const axiosPrivate = useAxiosPrivate();
  const { sessionDetails } = useSessionStore();
  const orgId = sessionDetails?.orgId;

  const fetchActivity = useCallback(async () => {
    if (!orgId) {
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);

    try {
      const url = `/api/v1/unstract/${orgId}/metrics/recent-activity/?limit=${limit}`;
      const response = await axiosPrivate.get(url);
      setData(response.data);
    } catch (err) {
      setError(err.response?.data?.message || "Failed to fetch activity");
    } finally {
      setLoading(false);
    }
  }, [axiosPrivate, orgId, limit]);

  useEffect(() => {
    if (orgId) {
      fetchActivity();
    } else {
      setData(null);
      setLoading(false);
      setError(null);
    }
  }, [orgId, limit]);

  return { data, loading, error, refetch: fetchActivity };
}

/**
 * Hook for fetching LLM token usage grouped by deployment type.
 * Uses localStorage caching with 1-hour TTL per deployment type.
 * Supports manual refresh that bypasses both frontend and backend caches.
 *
 * @param {string} deploymentType - One of "API", "ETL", "TASK", "WF"
 * @param {string} startDate - Start date (ISO 8601)
 * @param {string} endDate - End date (ISO 8601)
 * @return {Object} { data, loading, error, refetch }
 */
function useDeploymentUsage(deploymentType, startDate, endDate) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const axiosPrivate = useAxiosPrivate();
  const { sessionDetails } = useSessionStore();
  const orgId = sessionDetails?.orgId;

  const fetchUsage = useCallback(
    async (skipCache = false) => {
      if (!orgId || !deploymentType || !startDate || !endDate) {
        setLoading(false);
        return;
      }

      setError(null);
      const cacheKey = `deployment_usage_${deploymentType}`;
      const cacheParams = { org: orgId, deploymentType, startDate, endDate };

      // Check cache first (unless skip requested)
      if (!skipCache) {
        const cached = getCached(cacheKey, cacheParams);
        if (cached) {
          setData(cached);
          setLoading(false);
          return;
        }
      }

      setLoading(true);

      try {
        const params = new URLSearchParams();
        params.append("start_date", startDate);
        params.append("end_date", endDate);
        params.append("deployment_type", deploymentType);
        if (skipCache) {
          params.append("refresh", "true");
        }
        const url = `/api/v1/unstract/${orgId}/metrics/workflow-token-usage/?${params}`;
        const response = await axiosPrivate.get(url);
        setData(response.data);
        setCache(cacheKey, cacheParams, response.data);
      } catch (err) {
        setError(
          err.response?.data?.message || "Failed to fetch deployment usage",
        );
      } finally {
        setLoading(false);
      }
    },
    [axiosPrivate, orgId, deploymentType, startDate, endDate],
  );

  useEffect(() => {
    if (orgId && deploymentType && startDate && endDate) {
      fetchUsage();
    } else {
      setData(null);
      setLoading(false);
      setError(null);
    }
  }, [orgId, deploymentType, startDate, endDate]);

  // refetch bypasses both frontend and backend caches
  const refetch = useCallback(() => fetchUsage(true), [fetchUsage]);

  return { data, loading, error, refetch };
}

/**
 * Hook for fetching subscription usage data (cloud-only).
 * Calls /subscription/usage/ and /subscription/usage/daily/ endpoints.
 * Returns null gracefully on OSS where these endpoints don't exist.
 *
 * @return {Object} { data, loading, error, refetch }
 */
function useSubscriptionUsage() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const axiosPrivate = useAxiosPrivate();
  const { sessionDetails } = useSessionStore();
  const orgId = sessionDetails?.orgId;

  const fetchUsage = useCallback(async () => {
    if (!orgId) {
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);

    try {
      const baseUrl = `/api/v1/unstract/${orgId}`;
      const [totalRes, dailyRes] = await Promise.all([
        axiosPrivate.get(`${baseUrl}/subscription/usage/`),
        axiosPrivate.get(`${baseUrl}/subscription/usage/daily/`),
      ]);

      const totalPages = totalRes.data?.usage_data?.pages_processed || 0;
      const dailyUsage = (dailyRes.data?.usage_data?.usage || []).map(
        (item) => ({
          key: item.record_date,
          pagesExtracted: item.pages_processed,
          date: item.record_date,
        }),
      );

      setData({ totalPages, dailyUsage });
    } catch (err) {
      // 404 = endpoints don't exist (OSS) — not an error, just no data
      if (err.response?.status === 404) {
        setData(null);
      } else {
        setError(
          err.response?.data?.message || "Failed to fetch subscription usage",
        );
      }
    } finally {
      setLoading(false);
    }
  }, [axiosPrivate, orgId]);

  useEffect(() => {
    if (orgId) {
      fetchUsage();
    } else {
      setData(null);
      setLoading(false);
      setError(null);
    }
  }, [orgId]);

  return { data, loading, error, refetch: fetchUsage };
}

export {
  NOT_REFRESHED,
  useDeploymentUsage,
  useMetricsOverview,
  usePageTotals,
  useRecentActivity,
  useSubscriptionUsage,
  useSuperExtractUsage,
};
