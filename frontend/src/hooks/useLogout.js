import { clearBrowserStorage } from "@v1";
import Cookies from "js-cookie";
import { usePostHog } from "posthog-js/react";

import { getSessionData } from "../helpers/GetSessionData";
import { getBaseUrl } from "../helpers/GetStaticData";
import { useSessionStore } from "../store/session-store";

function useLogout() {
  const setSessionDetails = useSessionStore((state) => state.setSessionDetails);
  const setLogoutLoading = useSessionStore((state) => state.setLogoutLoading);
  const posthog = usePostHog();

  const clearSessionCookies = () => {
    Cookies.remove("sessionid");
    Cookies.remove("csrftoken");
  };

  // `redirectUrl`: where a sign-out the caller already ran on the server sends
  // the browser (sign out everywhere's identity provider logout). Anything but
  // an http(s) URL, such as the click event when this is an onClick handler,
  // falls back to the GET logout.
  return (redirectUrl) => {
    setLogoutLoading(true);
    setSessionDetails(getSessionData(null));
    posthog.reset();
    clearSessionCookies();
    clearBrowserStorage();
    // A page navigation, not a request: the backend redirects to the identity
    // provider's logout, which answers no CORS request from this origin, and
    // the provider sends the browser on to /landing.
    window.location.href =
      httpUrl(redirectUrl) ?? `${getBaseUrl()}/api/v1/logout`;
  };
}

function httpUrl(value) {
  if (typeof value !== "string" || value === "") {
    return null;
  }
  try {
    const url = new URL(value, window.location.origin);
    return url.protocol === "https:" || url.protocol === "http:"
      ? url.href
      : null;
  } catch {
    return null;
  }
}

export default useLogout;
