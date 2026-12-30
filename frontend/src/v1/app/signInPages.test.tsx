import { configure, render, screen, waitFor } from "@testing-library/react";
import { PAGES } from "@v1/app/registry/entries";
import type { PageKey } from "@v1/app/registry/types";
import type { LandingHomeProps } from "@v1/lib/landing";
import type { PluginManifest } from "@v1/lib/plugins";
import {
  DEFAULT_SESSION,
  HttpResponse,
  http,
  makeSession,
  mockApi,
} from "@v1/test";
import {
  guestHandlers,
  organizationRow,
  sessionHandlers,
} from "@v1/test/fixtures/session";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { V1App, v1QueryClient } from "./V1App";

vi.mock("posthog-js", () => ({ default: { reset: vi.fn(), __loaded: false } }));

const plugin = vi.hoisted(() => ({
  slots: {} as Record<string, unknown>,
}));
vi.mock("@v1/plugins", async () => {
  const { buildRegistry, makeSlot } = await import("@v1/lib/plugins");
  const registry = buildRegistry(
    [
      {
        id: "home",
        distributions: ["cloud"],
        slots: {
          "landing.home": () =>
            (plugin.slots["landing.home"] as () => Promise<never>)(),
        } as PluginManifest["slots"],
      },
    ],
    "cloud",
  );
  const empty = buildRegistry([], "cloud");
  const Filled = makeSlot(registry, () => undefined);
  const Empty = makeSlot(empty, () => undefined);
  return {
    registry,
    PluginSlot: (props: Parameters<typeof Filled>[0]) =>
      plugin.slots["landing.home"] ? (
        <Filled {...props} />
      ) : (
        <Empty {...props} />
      ),
  };
});

configure({ asyncUtilTimeout: 3000 });

const ORG = DEFAULT_SESSION.organization.urlName;
const HOME = `/${ORG}/onboard`;
const other = makeSession({
  organization: { id: "org-2", name: "Other", urlName: "other" },
});
const several = {
  current: null,
  organizations: [organizationRow(DEFAULT_SESSION), organizationRow(other)],
};

/** Both pages, each at its own URL, as the version switch serves them. */
function Pages() {
  const key: PageKey =
    useLocation().pathname === "/setOrg" ? "PORT-SET-ORG" : "PORT-SIGN-IN";
  const entry = PAGES.find((candidate) => candidate.page === key);
  if (!entry) {
    throw new Error(`${key} is not declared`);
  }
  return <V1App key={key} entry={entry} />;
}

function open(url: string) {
  // The gate reads the page's own URL before the first render.
  window.history.replaceState(null, "", url);
  render(
    <MemoryRouter initialEntries={[url]}>
      <Pages />
    </MemoryRouter>,
  );
}

const storesProduct = (seen: string[], status = 200) =>
  http.put("/api/v1/users/me/product-preference/", async ({ request }) => {
    const { product } = (await request.json()) as { product: string };
    seen.push(`PUT ${product}`);
    return HttpResponse.json({}, { status });
  });

let replace: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  v1QueryClient.clear();
  plugin.slots = {};
  replace = vi
    .spyOn(window.location, "replace")
    .mockImplementation(() => undefined);
});
afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe("the sign-in page, as the registry declares it", () => {
  it("opens for a guest, whose product cannot be stored yet", async () => {
    const seen: string[] = [];
    mockApi(storesProduct(seen, 401), ...guestHandlers());
    open("/landing?selectedProduct=unstract");
    expect(
      await screen.findByRole("heading", { name: "Log in" }),
    ).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("takes a signed-in user into the app", async () => {
    mockApi(...sessionHandlers(DEFAULT_SESSION));
    open("/landing");
    await waitFor(() => expect(replace).toHaveBeenCalledWith(HOME));
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  });

  it("stores the product the login started from before it reads the session", async () => {
    const seen: string[] = [];
    mockApi(storesProduct(seen), ...sessionHandlers(DEFAULT_SESSION, { seen }));
    open("/landing?selectedProduct=unstract");
    await waitFor(() => expect(replace).toHaveBeenCalledWith(HOME));
    expect(seen.slice(0, 2)).toEqual(["PUT unstract", "GET /api/v1/session"]);
  });

  it("enters the app even when the product cannot be stored", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mockApi(storesProduct([], 500), ...sessionHandlers(DEFAULT_SESSION));
    open("/landing?selectedProduct=unstract");
    await waitFor(() => expect(replace).toHaveBeenCalledWith(HOME));
  });

  it("stores no product the backend does not know", async () => {
    const seen: string[] = [];
    mockApi(storesProduct(seen), ...sessionHandlers(DEFAULT_SESSION));
    open("/landing?selectedProduct=nope");
    await waitFor(() => expect(replace).toHaveBeenCalledWith(HOME));
    expect(seen).toEqual([]);
  });

  it.each([
    ["the last-used product", "", "llm-whisperer"],
    ["the query's product over it", "?selectedProduct=unstract", "unstract"],
  ])("gives a plugin %s", async (_name, query, expected) => {
    plugin.slots["landing.home"] = async () => ({
      default: ({ product, session }: LandingHomeProps) => (
        <p>
          {product} for {session.organization.name}
        </p>
      ),
    });
    mockApi(
      storesProduct([]),
      http.get("/api/v1/session", () =>
        HttpResponse.json({
          id: 1,
          email: "ada@example.com",
          organization_id: "org-1",
          role: "admin",
          is_staff: false,
          last_product: "llm-whisperer",
        }),
      ),
      ...sessionHandlers(DEFAULT_SESSION),
    );
    open(`/landing${query}`);
    expect(
      await screen.findByText(`${expected} for ${ORG}`),
    ).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });
});

describe("the organisation picker, as the registry declares it", () => {
  it("opens for a user in several organisations, from the sign-in page too", async () => {
    mockApi(...sessionHandlers(DEFAULT_SESSION, several));
    open("/landing");
    expect(
      await screen.findByRole("heading", { name: "Choose an organisation" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("radio")).toHaveLength(2);
  });

  it("is skipped by a user with one organisation", async () => {
    mockApi(...sessionHandlers(DEFAULT_SESSION, { current: null }));
    open("/setOrg");
    await waitFor(() => expect(replace).toHaveBeenCalledWith(HOME));
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  });

  it("sends a guest to sign in", async () => {
    mockApi(...guestHandlers());
    open("/setOrg");
    expect(
      await screen.findByRole("heading", { name: "Log in" }),
    ).toBeInTheDocument();
  });
});
