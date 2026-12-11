import { describe, expect, it, vi } from "vitest";
import { platformVersion } from "./runtimeConfig";

describe("platformVersion", () => {
  it("prefers the run-time config", () => {
    vi.stubGlobal("RUNTIME_CONFIG", { version: " v0.176.0 " });
    vi.stubEnv("VITE_VERSION", "v0.1.0");
    expect(platformVersion()).toBe("v0.176.0");
  });

  it("falls back to the build's version", () => {
    vi.stubGlobal("RUNTIME_CONFIG", { version: "" });
    vi.stubEnv("VITE_VERSION", "v0.1.0");
    expect(platformVersion()).toBe("v0.1.0");
  });

  it("is undefined when neither names one", () => {
    vi.stubGlobal("RUNTIME_CONFIG", "nonsense");
    vi.stubEnv("VITE_VERSION", "");
    expect(platformVersion()).toBeUndefined();
  });
});
