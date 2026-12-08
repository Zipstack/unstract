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

const POPUP_FEATURES =
  "toolbar=no,scrollbars=yes,resizable=yes,top=200,left=500,width=500,height=600";

/** Signs in to `backend` for `providerId` in a popup; `start` must run from a click. */
export function useOAuthSignIn(
  providerId: string,
  backend: string | null,
): Readonly<{ state: OAuthState; start: () => void; reset: () => void }> {
  const [state, setState] = useState<OAuthState>({ status: "idle" });
  const keyRef = useRef<string | null>(null);
  const statusKey = oauthStatusKey(providerId);

  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key !== statusKey || event.newValue === null) {
        return;
      }
      localStorage.removeItem(statusKey);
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
  }, [statusKey]);

  const start = useCallback(() => {
    if (!backend) {
      return;
    }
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
    getOAuthCacheKey(backend).then(
      (cacheKey) => {
        keyRef.current = cacheKey;
        popup.location.href = oauthLoginUrl(backend, cacheKey);
      },
      (error: unknown) => {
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
  }, [backend, providerId, statusKey]);

  const reset = useCallback(() => {
    keyRef.current = null;
    setState({ status: "idle" });
  }, []);

  return { state, start, reset };
}
