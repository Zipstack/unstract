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
 * done, whichever user signed in, so a step must be the org's, not a user's.
 * A 2xx is done, and so is a 409 or a 400 saying it "already exists", which
 * is how a step already taken answers. Anything else fails the test, a
 * redirect included: following one would turn the POST into a GET.
 */

import type { APIRequestContext, BrowserContext } from "@playwright/test";
import { BACKEND_URL, ORG_SETUP_ENV, rawOrgSetup } from "./env.ts";

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/**
 * `path` under `prefix`, or null when it would resolve anywhere else or not
 * parse at all, so the caller's error names the variable.
 */
function urlUnder(prefix: string, path: string): string | null {
  const root = new URL(`${prefix}/`);
  let url: URL;
  try {
    url = new URL(path.replace(/^\/+/, ""), root);
  } catch {
    return null;
  }
  const inside =
    url.origin === root.origin &&
    url.pathname.startsWith(root.pathname) &&
    url.pathname !== root.pathname &&
    !url.search &&
    !url.hash;
  return inside ? url.href : null;
}

export function parseOrgSetup(raw: string | undefined): string[] {
  if (!raw?.trim()) {
    return [];
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    throw new Error(`${ORG_SETUP_ENV} is not valid JSON: ${errorText(err)}`);
  }
  if (!Array.isArray(parsed)) {
    throw new TypeError(
      `${ORG_SETUP_ENV} must be a JSON list of paths, got ${JSON.stringify(parsed)}`,
    );
  }
  for (const path of parsed) {
    if (typeof path !== "string") {
      throw new TypeError(
        `${ORG_SETUP_ENV}: ${JSON.stringify(path)} is not a path under the org's API root`,
      );
    }
    // Checked against a stand-in root: where it resolves depends only on it.
    if (
      /^[a-z][a-z0-9+.-]*:/i.test(path) ||
      !urlUnder("https://org.invalid/api/v1/unstract/org", path)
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
    const url = urlUnder(prefix, path);
    if (!url) {
      throw new Error(
        `${ORG_SETUP_ENV}: ${JSON.stringify(path)} is not a path under ${prefix}/`,
      );
    }
    if (done.has(url)) {
      continue;
    }
    const res = await api
      .post(url, { headers, failOnStatusCode: false, maxRedirects: 0 })
      .catch((err: unknown) => {
        throw new Error(
          `${ORG_SETUP_ENV}: POST ${url} failed: ${errorText(err)}`,
        );
      });
    const body = await res.text().catch(() => "");
    if (!res.ok() && !alreadyDone(res.status(), body)) {
      throw new Error(
        `${ORG_SETUP_ENV}: POST ${url} failed: ${res.status()} ${body.slice(0, 200)}`.trim(),
      );
    }
    done.add(url);
  }
}

/**
 * Runs `paths` for the organisation `orgId` that `context` has set, with the
 * context's own session and CSRF token.
 */
export async function setUpOrg(
  context: BrowserContext,
  orgId: string,
  paths: readonly string[],
  backendUrl: string = BACKEND_URL,
): Promise<void> {
  if (!paths.length) {
    return;
  }
  const token = (await context.cookies()).find(
    (c) => c.name === "csrftoken",
  )?.value;
  await runOrgSetup(
    context.request,
    `${backendUrl}/api/v1/unstract/${orgId}`,
    paths,
    token ? { "X-CSRFToken": token } : {},
  );
}
