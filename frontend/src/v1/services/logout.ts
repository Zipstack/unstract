import { onSignedOutElsewhere } from "@v1/lib/browserStorage";

/** POST answers with the sign-out URL; GET ends the session and redirects (v0's path). */
export const LOGOUT_PATH = "/api/v1/logout";

/**
 * When another tab signs out, signs this tab out through the GET logout, as
 * v0 does (see onSignedOutElsewhere). Mount once at the app root. When the
 * backend drops GET logout, move this to the POST too, without announcing the
 * sign-out again. It loads no HTTP client, so v0 can import it through `@v1`.
 */
export function signOutWhenSignedOutElsewhere(
  isSignedOut?: () => boolean,
): () => void {
  return onSignedOutElsewhere(
    () => window.location.assign(LOGOUT_PATH),
    isSignedOut,
  );
}

/**
 * How long followRefusalLogout waits. Unstract ID answers its logout within
 * its 3-second back-channel deadline. After this, showing the refusal matters
 * more than the logout.
 */
export const REFUSAL_LOGOUT_TIMEOUT_MS = 5000;

/**
 * After a refused sign-in, ends the identity provider's session as the
 * sign-out would have.
 *
 * `body` is the 412 from GET /api/v1/organization. The backend has signed the
 * session out, and `logout_url` is where that sign-out would have redirected
 * the browser. Behind Unstract ID it is Unstract ID's logout, on this origin.
 * Requesting it ends Unstract ID's session; otherwise the next sign-in reuses
 * the refused login instead of asking the identity provider again.
 *
 * A URL on another origin is skipped: a background request cannot complete
 * it, and navigating there would hide the error page. Never rejects.
 *
 * It loads no HTTP client, so v0 can import it through `@v1`.
 */
export async function followRefusalLogout(
  body: unknown,
  timeoutMs = REFUSAL_LOGOUT_TIMEOUT_MS,
): Promise<void> {
  const { logout_url: logoutUrl } = (body ?? {}) as { logout_url?: unknown };
  if (typeof logoutUrl !== "string" || logoutUrl === "") {
    return;
  }
  let url: URL;
  try {
    url = new URL(logoutUrl, window.location.origin);
  } catch {
    return;
  }
  if (url.origin !== window.location.origin) {
    return;
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    // Unstract ID ends its session before it redirects, and the redirect goes
    // to the sign-in page or another provider's logout, so it is not followed.
    const response = await fetch(url, {
      credentials: "same-origin",
      redirect: "manual",
      signal: controller.signal,
    });
    // The redirect arrives as an opaque response with status 0. A 4xx or 5xx
    // means the logout was refused (Unstract ID answers 400) and its session
    // survives.
    if (response.status >= 400) {
      console.error(
        `Logout after a refused sign-in answered ${response.status}`,
      );
    }
  } catch (error) {
    // Timed out or offline. Its session survives until the next sign-in.
    console.error("Logout after a refused sign-in failed", error);
  } finally {
    clearTimeout(timer);
  }
}
