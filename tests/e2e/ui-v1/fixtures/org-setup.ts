/**
 * Org-scoped POSTs run once after sign-in, from UNSTRACT_E2E_ORG_SETUP: a
 * JSON list of paths under `/api/v1/unstract/<orgId>/`.
 *
 * For first-run steps a real user takes in the app before the pages under
 * test are reachable, which a fresh stack's organisation has not taken. A
 * deployment sets it for its own group; unset, nothing is sent.
 *
 *   UNSTRACT_E2E_ORG_SETUP='["some/first-run/step/"]'
 *
 * Each path is POSTed with no body after the organisation is set, before the
 * test's first page, and once per worker: later sessions skip a path already
 * done. A 2xx is done, and so is a 409 or a 400 saying it "already exists",
 * which is how a step already taken answers. Anything else fails the test.
 */

import type { APIRequestContext } from "@playwright/test";
import { ORG_SETUP_ENV, rawOrgSetup } from "./env.ts";

/** Parses UNSTRACT_E2E_ORG_SETUP; unset or blank is no setup. */
export function parseOrgSetup(raw: string | undefined): string[] {
  if (!raw?.trim()) {
    return [];
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    throw new Error(
      `${ORG_SETUP_ENV} is not valid JSON: ${err instanceof Error ? err.message : String(err)}`,
    );
  }
  if (!Array.isArray(parsed)) {
    throw new Error(
      `${ORG_SETUP_ENV} must be a JSON list of paths, got ${JSON.stringify(parsed)}`,
    );
  }
  for (const path of parsed) {
    if (
      typeof path !== "string" ||
      !path.trim() ||
      /^[a-z][a-z0-9+.-]*:/i.test(path) ||
      path.split("/").includes("..")
    ) {
      throw new Error(
        `${ORG_SETUP_ENV}: ${JSON.stringify(path)} is not a path under the org's API root`,
      );
    }
  }
  return parsed as string[];
}

/** This run's setup. Parsed once, so a malformed value fails the whole run. */
export const ORG_SETUP = parseOrgSetup(rawOrgSetup());

/** Whether a refused POST means the step was already taken. */
export function alreadyDone(status: number, body: string): boolean {
  return status === 409 || (status === 400 && /already exists/i.test(body));
}

/** URLs this worker has already set up. */
const done = new Set<string>();

/**
 * POSTs each of `paths` under `prefix` (`.../api/v1/unstract/<orgId>`) that
 * this worker has not done yet; throws on the first one that fails.
 */
export async function runOrgSetup(
  api: APIRequestContext,
  prefix: string,
  paths: readonly string[],
  headers: Record<string, string>,
): Promise<void> {
  for (const path of paths) {
    const url = `${prefix}/${path.replace(/^\//, "")}`;
    if (done.has(url)) {
      continue;
    }
    const res = await api.post(url, { headers, failOnStatusCode: false });
    const body = await res.text().catch(() => "");
    if (!res.ok() && !alreadyDone(res.status(), body)) {
      throw new Error(
        `${ORG_SETUP_ENV}: POST ${url} failed: ${res.status()} ${body.slice(0, 200)}`.trim(),
      );
    }
    done.add(url);
  }
}
