import { getOAuthCacheKey, oauthLoginUrl } from "@v1/services/oauth";
import { useCallback, useEffect, useRef, useState } from "react";

/*
 * The connector OAuth sign-in, kept as v0 runs it so the backend and v0's
 * `/oauth-status` page stay as they are: the popup inherits the connector id
 * through sessionStorage, and `/oauth-status` writes the outcome to
 * localStorage, which the opener hears as a `storage` event.
 */

/** v0's keys, shared with its `/oauth-status` page. */
export const OAUTH_CURRENT_CONNECTOR = "oauth-current-connector";
export const oauthStatusKey = (providerId: string) =>
  `oauth-status-${providerId}`;

export type OAuthState =
  | Readonly<{ status: "idle" }>
  | Readonly<{ status: "pending" }>
  /** The browser refused the popup: ask the user to allow it and retry. */
  | Readonly<{ status: "blocked" }>
  | Readonly<{ status: "signed-in"; cacheKey: string }>
  | Readonly<{ status: "failed"; message: string }>;

const POPUP_POLL_MS = 500;

const POPUP_FEATURES =
  "toolbar=no,scrollbars=yes,resizable=yes,top=200,left=500,width=500,height=600";

/** Signs in to `backend` for `providerId` in a popup; `start` must run from a click. */
export function useOAuthSignIn(
  providerId: string,
  backend: string | null,
): Readonly<{ state: OAuthState; start: () => void; reset: () => void }> {
  const [state, setState] = useState<OAuthState>({ status: "idle" });
  const keyRef = useRef<string | null>(null);
  const watchRef = useRef<number | null>(null);
  // A key request from an abandoned attempt must not overwrite the current one.
  const attemptRef = useRef(0);

  const stopWatching = useCallback(() => {
    if (watchRef.current !== null) {
      window.clearInterval(watchRef.current);
      watchRef.current = null;
    }
  }, []);
  useEffect(() => stopWatching, [stopWatching]);
  const statusKey = oauthStatusKey(providerId);

  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key !== statusKey || event.newValue === null) {
        return;
      }
      localStorage.removeItem(statusKey);
      stopWatching();
      if (event.newValue === "success" && keyRef.current) {
        setState({ status: "signed-in", cacheKey: keyRef.current });
      } else {
        setState({
          status: "failed",
          message: "The sign-in did not complete. Try again.",
        });
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [statusKey, stopWatching]);

  const start = useCallback(() => {
    if (!backend) {
      return;
    }
    attemptRef.current += 1;
    const attempt = attemptRef.current;
    keyRef.current = null;
    // Opened before any await, so it still counts as the click's popup.
    // The popup copies sessionStorage when it opens, so the id goes in first.
    sessionStorage.setItem(OAUTH_CURRENT_CONNECTOR, providerId);
    localStorage.removeItem(statusKey);
    const popup = window.open("", "_blank", POPUP_FEATURES);
    if (!popup) {
      sessionStorage.removeItem(OAUTH_CURRENT_CONNECTOR);
      setState({ status: "blocked" });
      return;
    }
    setState({ status: "pending" });
    stopWatching();
    // A popup closed before it reports leaves nothing to wait for. The
    // storage event can trail the close, so the outcome is read once more.
    watchRef.current = window.setInterval(() => {
      if (!popup.closed) {
        return;
      }
      stopWatching();
      const outcome = localStorage.getItem(statusKey);
      localStorage.removeItem(statusKey);
      setState((current) => {
        if (current.status !== "pending") {
          return current;
        }
        return outcome === "success" && keyRef.current
          ? { status: "signed-in", cacheKey: keyRef.current }
          : {
              status: "failed",
              message: "The sign-in window closed before it finished.",
            };
      });
    }, POPUP_POLL_MS);
    getOAuthCacheKey(backend).then(
      (cacheKey) => {
        if (attempt !== attemptRef.current) {
          return;
        }
        keyRef.current = cacheKey;
        popup.location.href = oauthLoginUrl(backend, cacheKey);
      },
      (error: unknown) => {
        if (attempt !== attemptRef.current) {
          return;
        }
        stopWatching();
        popup.close();
        setState({
          status: "failed",
          message:
            error instanceof Error
              ? error.message
              : "The sign-in could not start.",
        });
      },
    );
  }, [backend, providerId, statusKey, stopWatching]);

  const reset = useCallback(() => {
    stopWatching();
    attemptRef.current += 1;
    keyRef.current = null;
    setState({ status: "idle" });
  }, [stopWatching]);

  return { state, start, reset };
}
