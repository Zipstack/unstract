/*
 * Values the deployment sets at run time (`window.RUNTIME_CONFIG`, written
 * into the page by the container), else at build time (`VITE_*`). The same
 * sources, in the same order, as v0's `src/config.js`.
 */

type RuntimeConfig = Readonly<{ version?: unknown }>;

function runtimeConfig(): RuntimeConfig {
  const config = (window as { RUNTIME_CONFIG?: unknown }).RUNTIME_CONFIG;
  return config && typeof config === "object" ? (config as RuntimeConfig) : {};
}

/** The build this deployment runs ("v0.176.0"), or undefined when none is set. */
export function platformVersion(): string | undefined {
  const value = runtimeConfig().version || import.meta.env.VITE_VERSION;
  return typeof value === "string" && value.trim() !== ""
    ? value.trim()
    : undefined;
}
