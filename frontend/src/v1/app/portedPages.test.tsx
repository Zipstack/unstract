import { configure, render, screen } from "@testing-library/react";
import { PAGES } from "@v1/app/registry/entries";
import type { PageKey } from "@v1/app/registry/types";
import { DEFAULT_SESSION, mockApi } from "@v1/test";
import { guestHandlers, sessionHandlers } from "@v1/test/fixtures/session";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { V1App, v1QueryClient } from "./V1App";

vi.mock("posthog-js", () => ({ default: { reset: vi.fn(), __loaded: false } }));

// No plugin fills the slots, so each host page shows its own "not available" heading.
vi.mock("@v1/plugins", async () => {
  const { buildRegistry, makeSlot } = await import("@v1/lib/plugins");
  const registry = buildRegistry([], "oss");
  return { registry, PluginSlot: makeSlot(registry, () => undefined) };
});

// The session loads before the page, and the first v1 render loads its chunks: past findBy's 1 s default under coverage.
configure({ asyncUtilTimeout: 3000 });

const ORG = DEFAULT_SESSION.organization.urlName;
const MARKETPLACE = "Marketplace activation is not available in this build";
const CHECKOUT = "Custom plan checkout is not available in this build";
const STATIC_LANDING = "/llm-whisperer/marketplace-landing";
const ORG_LANDING = `/llm-whisperer/${ORG}/marketplace-landing`;
const CHECKOUT_URL = "/llm-whisperer/custom-checkout";

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

function open(page: PageKey, url: string, who: "guest" | "member") {
  const entry = PAGES.find((candidate) => candidate.page === page);
  if (!entry) {
    throw new Error(`${page} is not declared`);
  }
  mockApi(
    ...(who === "guest" ? guestHandlers() : sessionHandlers(DEFAULT_SESSION)),
  );
  render(
    <MemoryRouter initialEntries={[url]}>
      <V1App entry={entry} />
      <Where />
    </MemoryRouter>,
  );
}

const leftFor = (path: string) =>
  vi.waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent(path));

beforeEach(() => v1QueryClient.clear());

describe("the ported LLMWhisperer pages, as the registry declares them", () => {
  it.each([
    "guest",
    "member",
  ] as const)("opens the marketplace landing for a %s at the URL Tackle redirects to", async (who) => {
    open("PORT-LW-MARKETPLACE", STATIC_LANDING, who);
    expect(await screen.findByText(MARKETPLACE)).toBeInTheDocument();
    expect(screen.queryByText(CHECKOUT)).not.toBeInTheDocument();
  });

  it("opens the marketplace landing for a member at their organisation's URL", async () => {
    open("PORT-LW-MARKETPLACE", ORG_LANDING, "member");
    expect(await screen.findByText(MARKETPLACE)).toBeInTheDocument();
  });

  it("sends a guest at an organisation's marketplace landing to sign in", async () => {
    open("PORT-LW-MARKETPLACE", ORG_LANDING, "guest");
    await leftFor("/landing");
    expect(screen.queryByText(MARKETPLACE)).not.toBeInTheDocument();
  });

  it("sends a member at another organisation's marketplace landing away", async () => {
    open(
      "PORT-LW-MARKETPLACE",
      "/llm-whisperer/someone-else/marketplace-landing",
      "member",
    );
    await leftFor("/landing");
    expect(screen.queryByText(MARKETPLACE)).not.toBeInTheDocument();
  });

  it("opens the custom plan checkout for a member", async () => {
    open("PORT-LW-CHECKOUT", CHECKOUT_URL, "member");
    expect(await screen.findByText(CHECKOUT)).toBeInTheDocument();
    expect(screen.queryByText(MARKETPLACE)).not.toBeInTheDocument();
  });

  it("sends a guest at the custom plan checkout to sign in", async () => {
    open("PORT-LW-CHECKOUT", CHECKOUT_URL, "guest");
    await leftFor("/landing");
    expect(screen.queryByText(CHECKOUT)).not.toBeInTheDocument();
  });
});
