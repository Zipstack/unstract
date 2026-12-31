import { configure, render, screen } from "@testing-library/react";
import { DEMO_PAGES } from "@v1/app/registry/entries";
import type { RegistryEntry, RouteAccess } from "@v1/app/registry/types";
import { expireSession } from "@v1/services/context";
import {
  DEFAULT_SESSION,
  HttpResponse,
  http,
  makeSession,
  mockApi,
} from "@v1/test";
import { sessionHandlers } from "@v1/test/fixtures/session";
import { MemoryRouter } from "react-router-dom";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { shellProduct, V1App, v1QueryClient } from "./V1App";

vi.mock("posthog-js", () => ({ default: { reset: vi.fn(), __loaded: false } }));

// Core tests render without plugins, whatever the build's distribution.
vi.mock("@v1/plugins", async () => {
  const { buildRegistry, makeSlot } = await import("@v1/lib/plugins");
  const registry = buildRegistry([], "oss");
  return { registry, PluginSlot: makeSlot(registry, () => undefined) };
});

// The session loads before the page, and the first v1 render loads its chunks: past findBy's 1 s default under coverage.
configure({ asyncUtilTimeout: 3000 });

const ORG = DEFAULT_SESSION.organization.urlName;

async function renderDemo(entry = DEMO_PAGES[0], at = `/${ORG}/v1-demo`) {
  mockApi(
    ...sessionHandlers(DEFAULT_SESSION),
    http.get("/api/v1/unstract/:org/adapter/", () => HttpResponse.json([])),
  );
  const view = render(
    <MemoryRouter initialEntries={[at]}>
      <V1App entry={entry} />
    </MemoryRouter>,
  );
  await screen.findByTestId("v1-demo");
  return view;
}

// Loaded up front, so no test's wait has to cover importing the page.
beforeAll(async () => {
  await import("@v1/pages/demo");
});

beforeEach(() => v1QueryClient.clear());

describe("V1App session expiry", () => {
  it.each([
    ["answers with the sign-out URL", 200, "http://localhost:3000/landing"],
    ["fails", 500, "/api/v1/logout"],
  ])("leaves the page when the POST sign-out %s", async (_, status, target) => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const assign = vi
      .spyOn(window.location, "assign")
      .mockImplementation(() => undefined);
    mockApi(
      http.post("/api/v1/logout", () =>
        HttpResponse.json({ redirect_url: "/landing" }, { status }),
      ),
    );
    const { unmount } = await renderDemo();
    expireSession();
    await vi.waitFor(() => expect(assign).toHaveBeenCalledWith(target));
    unmount();
  });
});

describe("V1App guards", () => {
  it("guards a page with its registry access", async () => {
    mockApi(...sessionHandlers(makeSession({ role: "user" })));
    render(
      <MemoryRouter initialEntries={[`/${ORG}/v1-demo`]}>
        <V1App entry={{ ...DEMO_PAGES[0], access: "admin" }} />
      </MemoryRouter>,
    );
    expect(
      await screen.findByRole("heading", {
        name: "You don't have access to this page",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("v1-demo")).toBeNull();
  });
});

describe("V1App shell", () => {
  const rail = () => screen.queryByRole("navigation", { name: "Main" });

  it("wraps a signed-in organisation page in the shell", async () => {
    await renderDemo();
    expect(screen.getByRole("banner")).toBeInTheDocument();
    expect(rail()).toBeInTheDocument();
    expect(screen.getByRole("main")).toContainElement(
      screen.getByTestId("v1-demo"),
    );
  });

  it("renders a signed-in page outside an organisation with no shell", async () => {
    const outside = { ...DEMO_PAGES[0], v1Routes: ["/v1-demo-outside"] };
    await renderDemo(outside, "/v1-demo-outside");
    expect(rail()).toBeNull();
    expect(screen.queryByRole("banner")).toBeNull();
  });
});

describe("shellProduct", () => {
  const entry = (v1Routes: string[], access: RouteAccess = "authenticated") =>
    ({ ...DEMO_PAGES[0], v1Routes, access }) as RegistryEntry;

  it.each([
    [["/llm-whisperer/:orgName/playground"], "llm-whisperer"],
    [
      [
        "/llm-whisperer/:orgName/playground",
        "/llm-whisperer/:orgName/playground/*",
      ],
      "llm-whisperer",
    ],
    [["/:orgName/workflows"], "document-studio"],
    [["/:orgName/llm-whisperer"], "document-studio"],
    [["/verticals"], "verticals"],
    [["/verticals", "/verticals/subscriptions"], "verticals"],
  ])("frames %j in the %s shell", (routes, key) => {
    expect(shellProduct(entry(routes))?.key).toBe(key);
  });

  it.each([
    [["/landing"]],
    [["/llm-whisperer/marketplace-landing"]],
    [["/:orgName/a", "/llm-whisperer/:orgName/a"]],
    [["/verticalsx"]],
    [["/verticals", "/:orgName/a"]],
  ])("frames %j in no shell", (routes) => {
    expect(shellProduct(entry(routes))).toBeNull();
  });

  it("frames a guest page in no shell", () => {
    expect(shellProduct(entry(["/:orgName/a"], "guest"))).toBeNull();
  });

  it("frames a public page in no shell, even inside a product's organisation", () => {
    expect(
      shellProduct(entry(["/llm-whisperer/:orgName/x"], "public")),
    ).toBeNull();
  });

  // Such an entry never renders, as it has no route to match.
  it("frames a page with no routes in no shell", () => {
    expect(shellProduct(entry([]))).toBeNull();
  });
});
