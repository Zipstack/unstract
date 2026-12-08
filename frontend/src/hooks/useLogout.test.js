import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useSessionStore } from "../store/session-store";

vi.mock("posthog-js/react", () => ({
  usePostHog: () => ({ reset: vi.fn() }),
}));

const { default: useLogout } = await import("./useLogout.js");

describe("useLogout", () => {
  const original = window.location;

  afterEach(() => {
    Object.defineProperty(window, "location", {
      configurable: true,
      value: original,
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  // The backend's redirects end at the identity provider, which answers no
  // CORS request: only a page navigation can follow them to /landing.
  it("leaves the page for the backend logout", () => {
    const location = { href: "https://app.example/org/dashboard" };
    Object.defineProperty(window, "location", {
      configurable: true,
      value: location,
    });

    const { result } = renderHook(() => useLogout());
    result.current();

    expect(location.href).toMatch(/\/api\/v1\/logout$/);
    expect(useSessionStore.getState().isLogoutLoading).toBe(true);
  });

  // CASA 6.6.1: the user's data must not outlive the session in the browser.
  it("clears browser storage before leaving the page", () => {
    // Records what storage held when the page was left.
    const atLeave = [];
    const location = {};
    Object.defineProperty(location, "href", {
      get: () => "https://app.example/org/dashboard",
      set: () => {
        atLeave.push(window.localStorage.length, window.sessionStorage.length);
      },
    });
    Object.defineProperty(window, "location", {
      configurable: true,
      value: location,
    });
    window.localStorage.setItem("oauth-cachekey-google_drive", "cache-key");
    window.localStorage.setItem("unstract.v1.theme", "dark");
    window.sessionStorage.setItem("oauth-current-connector", "google_drive");

    const { result } = renderHook(() => useLogout());
    result.current();

    expect(
      window.localStorage.getItem("oauth-cachekey-google_drive"),
    ).toBeNull();
    expect(window.localStorage.getItem("unstract.v1.theme")).toBe("dark");
    expect(atLeave).toEqual([1, 0]);
  });

  // Sign out everywhere has already ended the session on the server.
  it("leaves for a sign-out URL the caller passes, but only an http(s) one", () => {
    for (const [given, expected] of [
      ["https://id.example/v2/logout", "https://id.example/v2/logout"],
      ["javascript:alert(1)", /\/api\/v1\/logout$/],
      [{ type: "click" }, /\/api\/v1\/logout$/],
    ]) {
      const location = {
        href: "https://app.example/org/dashboard",
        origin: "https://app.example",
      };
      Object.defineProperty(window, "location", {
        configurable: true,
        value: location,
      });
      const { result } = renderHook(() => useLogout());
      result.current(given);
      if (typeof expected === "string") {
        expect(location.href).toBe(expected);
      } else {
        expect(location.href).toMatch(expected);
      }
    }
  });

  // With the session already ended, the GET logout could no longer end the
  // identity provider's session, so sign out everywhere names its own fallback.
  it("leaves for the caller's fallback when its sign-out URL is unusable", () => {
    for (const [given, expected] of [
      ["https://id.example/v2/logout", "https://id.example/v2/logout"],
      [null, "/landing"],
      ["javascript:alert(1)", "/landing"],
    ]) {
      const location = {
        href: "https://app.example/org/dashboard",
        origin: "https://app.example",
      };
      Object.defineProperty(window, "location", {
        configurable: true,
        value: location,
      });
      const { result } = renderHook(() => useLogout());
      result.current(given, "/landing");
      expect(location.href).toBe(expected);
    }
  });
});
