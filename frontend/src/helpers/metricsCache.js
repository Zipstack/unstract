/**
 * sessionStorage cache utility for dashboard metrics.
 * Provides TTL-based caching matching backend cache TTLs.
 *
 * sessionStorage, not localStorage: the cache holds the organization's
 * business data, so no other tab or later visitor may read it. Logout clears
 * it; a session found ended (expiry, or the /landing a logout ends on) clears
 * it too (useUserSession), which also removes a reply that landed after the
 * logout cleanup.
 */

const CACHE_PREFIX = "dashboard_metrics_";

// Cache TTLs matching backend settings (in milliseconds)
const CACHE_TTL = {
  overview: 5 * 60 * 1000, // 5 minutes (DASHBOARD_CACHE_TTL_OVERVIEW)
  superextract: 5 * 60 * 1000, // Same as overview
  summary: 15 * 60 * 1000, // 15 minutes (DASHBOARD_CACHE_TTL_SUMMARY)
  series: 30 * 60 * 1000, // 30 minutes (DASHBOARD_CACHE_TTL_SERIES)
  "live-summary": 15 * 60 * 1000, // Same as summary
  "live-series": 30 * 60 * 1000, // Same as series
  workflow_token_usage: 60 * 60 * 1000, // 1 hour (DASHBOARD_CACHE_TTL_WORKFLOW_USAGE)
  "page-totals": 60 * 60 * 1000, // Same as workflow_token_usage
};

/**
 * Build a unique cache key from endpoint and params.
 *
 * @param {string} endpoint - API endpoint name
 * @param {Object} params - Query parameters
 * @return {string} Unique cache key
 */
function buildCacheKey(endpoint, params) {
  const sortedKeys = Object.keys(params).sort((a, b) => a.localeCompare(b));
  const paramStr = sortedKeys
    .map((k) => {
      let v = params[k];
      // Truncate ISO datetime strings to the minute so that
      // "2026-03-03T15:21:47.123Z" and "2026-03-03T15:21:02.456Z"
      // produce the same cache key within a 1-minute window.
      if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(v)) {
        v = v.slice(0, 16); // "2026-03-03T15:21"
      }
      return `${k}=${v}`;
    })
    .join("&");
  const hash = paramStr ? `_${encodeURIComponent(paramStr)}` : "";
  return `${CACHE_PREFIX}${endpoint}${hash}`;
}

/**
 * Get cached data if valid and not expired.
 *
 * @param {string} endpoint - API endpoint name
 * @param {Object} params - Query parameters used in the request
 * @param {number} since - Ignore data requested before this time (ms)
 * @return {Object|null} Cached data or null if not found/expired
 */
function getCached(endpoint, params = {}, since = 0) {
  try {
    const key = buildCacheKey(endpoint, params);
    const cached = sessionStorage.getItem(key);
    if (!cached) {
      return null;
    }

    const { data, expiry, timestamp } = JSON.parse(cached);
    if (Date.now() > expiry) {
      sessionStorage.removeItem(key);
      return null;
    }
    if (timestamp < since) {
      return null;
    }
    return data;
  } catch (error) {
    // Handle JSON parse errors or other issues
    console.warn("Cache read error:", error);
    return null;
  }
}

/**
 * Store data in cache with TTL, unless a newer request's data is there.
 *
 * @param {string} endpoint - API endpoint name
 * @param {Object} params - Query parameters used in the request
 * @param {Object} data - Data to cache
 * @param {number} requestedAt - When the data was requested (ms)
 */
function setCache(endpoint, params = {}, data, requestedAt = Date.now()) {
  try {
    const key = buildCacheKey(endpoint, params);
    const ttl = CACHE_TTL[endpoint] || CACHE_TTL.summary;
    if (getCached(endpoint, params, requestedAt + 1)) {
      return;
    }
    const entry = {
      data,
      expiry: requestedAt + ttl,
      timestamp: requestedAt,
    };
    sessionStorage.setItem(key, JSON.stringify(entry));
  } catch (error) {
    // Handle storage quota errors
    console.warn("Cache write error:", error);
    // Try to clear old cache entries if quota exceeded
    if (error.name === "QuotaExceededError") {
      clearMetricsCache();
    }
  }
}

/**
 * Remove expired metrics cache entries.
 * Call on dashboard mount to prevent sessionStorage bloat from old date ranges.
 */
function evictExpiredCache() {
  try {
    const keys = Object.keys(sessionStorage).filter((k) =>
      k.startsWith(CACHE_PREFIX),
    );
    keys.forEach((k) => {
      try {
        const { expiry } = JSON.parse(sessionStorage.getItem(k));
        if (!expiry || Date.now() > expiry) {
          sessionStorage.removeItem(k);
        }
      } catch {
        // Malformed cache entry — remove it
        sessionStorage.removeItem(k);
      }
    });
  } catch (error) {
    console.warn("Cache eviction error:", error);
  }
}

/**
 * Clear all metrics cache entries.
 * Useful when user manually refreshes or on logout.
 */
function clearMetricsCache() {
  try {
    const keys = Object.keys(sessionStorage).filter((k) =>
      k.startsWith(CACHE_PREFIX),
    );
    keys.forEach((k) => {
      sessionStorage.removeItem(k);
    });
  } catch (error) {
    console.warn("Cache clear error:", error);
  }
}

/**
 * Get cache entry metadata (for debugging).
 *
 * @param {string} endpoint - API endpoint name
 * @param {Object} params - Query parameters
 * @return {Object|null} Cache metadata or null
 */
function getCacheInfo(endpoint, params = {}) {
  try {
    const key = buildCacheKey(endpoint, params);
    const cached = sessionStorage.getItem(key);
    if (!cached) {
      return null;
    }

    const { expiry, timestamp } = JSON.parse(cached);
    return {
      key,
      timestamp: new Date(timestamp).toISOString(),
      expiry: new Date(expiry).toISOString(),
      ttlRemaining: Math.max(0, expiry - Date.now()),
      isExpired: Date.now() > expiry,
    };
  } catch (_error) {
    return null;
  }
}

export {
  CACHE_TTL,
  clearMetricsCache,
  evictExpiredCache,
  getCached,
  getCacheInfo,
  setCache,
};
