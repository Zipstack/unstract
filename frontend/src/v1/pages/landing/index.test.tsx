import { screen } from "@testing-library/react";
import type { LandingOffer, LandingOfferProps } from "@v1/lib/landing";
import {
  buildRegistry,
  makeSlot,
  type PluginManifest,
  PluginProvider,
} from "@v1/lib/plugins";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { renderV1 } from "@v1/test";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LandingPage } from "./index";

const FULL: LandingOffer = {
  products: ["flow", "unstract", "llm-whisperer"],
  loginUrl: "/api/v1/login?from=plugin",
  signUpUrl: "/api/v1/signup?from=plugin",
};

const offering =
  (offer: LandingOffer) =>
  async (): Promise<{ default: (props: LandingOfferProps) => never }> => ({
    default: ({ children }) => children(offer) as never,
  });

function open(
  query = "",
  slots: PluginManifest["slots"] = {},
  theme: "light" | "dark" | "unstract" = "light",
) {
  const registry = buildRegistry(
    [{ id: "offer", distributions: ["cloud"], slots }],
    "cloud",
  );
  return renderV1(
    <PluginProvider slot={makeSlot(registry, () => undefined)}>
      <LandingPage />
    </PluginProvider>,
    { route: `/landing${query}`, session: null, theme },
  );
}

const heading = (name: string) =>
  screen.findByRole("heading", { level: 1, name });
const link = (name: string) => screen.getByRole("link", { name });

afterEach(() => vi.restoreAllMocks());

describe("the sign-in page without a plugin", () => {
  it("offers Log in only: no sign-up, no other product, no credentials", async () => {
    open();
    expect(await heading("Log in")).toBeInTheDocument();
    expect(link("Log in")).toHaveAttribute("href", "/api/v1/login");
    expect(screen.queryByText("New here?")).not.toBeInTheDocument();
    expect(screen.queryByText(/One account for/)).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("shows Log in at the sign-up URL", async () => {
    open("?view=sign-up");
    expect(await heading("Log in")).toBeInTheDocument();
  });

  it("does not promise a product this build does not have", async () => {
    open("?selectedProduct=llm-whisperer");
    await heading("Log in");
    expect(screen.queryByText(/You'll land in/)).not.toBeInTheDocument();
  });

  it("names the product to land in and carries it through the login", async () => {
    open("?selectedProduct=unstract");
    await heading("Log in");
    expect(screen.getByText("Unstract Document Studio")).toBeInTheDocument();
    const url = new URL(link("Log in").getAttribute("href") ?? "", "http://x");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      selectedProduct: "unstract",
      redirect_url: "/landing?selectedProduct=unstract",
    });
  });

  it("ignores a product the backend does not know", async () => {
    open("?selectedProduct=%2F%2Fevil.example");
    await heading("Log in");
    expect(link("Log in")).toHaveAttribute("href", "/api/v1/login");
  });
});

describe("the sign-in page with a plugin's offer", () => {
  it("lists the products, and leads to Sign up and back, keeping the product", async () => {
    const { user } = open("?selectedProduct=llm-whisperer&code=USR", {
      "landing.offer": offering(FULL),
    });
    expect(await heading("Log in")).toBeInTheDocument();
    expect(
      screen.getByText(
        "One account for Unstract Flow, Document Studio and LLMWhisperer.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Unstract LLMWhisperer")).toBeInTheDocument();
    expect(link("Log in")).toHaveAttribute("href", FULL.loginUrl);

    await user.click(link("Sign up"));
    expect(await heading("Create your account")).toBeInTheDocument();
    expect(link("Create account")).toHaveAttribute("href", FULL.signUpUrl);
    // The login's error is not about signing up.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    await user.click(link("Log in"));
    expect(await heading("Log in")).toBeInTheDocument();
    expect(screen.getByText("Unstract LLMWhisperer")).toBeInTheDocument();
  });

  it("puts the sign-up plugin's content on Sign up only", async () => {
    const slots: PluginManifest["slots"] = {
      "landing.offer": offering(FULL),
      "landing.sign-up": async () => ({
        default: ({ product }) => <p>Extra for {product ?? "anyone"}</p>,
      }),
    };
    const { user } = open("", slots);
    await heading("Log in");
    expect(screen.queryByText("Extra for anyone")).not.toBeInTheDocument();
    await user.click(link("Sign up"));
    expect(await screen.findByText("Extra for anyone")).toBeInTheDocument();
    expect(screen.getByText(/You pick where to start next/)).toBeVisible();
  });

  it("shows the offer's notice", async () => {
    open("", {
      "landing.offer": offering({ ...FULL, notice: <p>Not served here</p> }),
    });
    expect(await screen.findByText("Not served here")).toBeInTheDocument();
  });

  it("waits for the plugin instead of flashing the plain page", () => {
    open("", { "landing.offer": () => new Promise(() => undefined) });
    expect(screen.getByTestId(STATE_TEST_IDS.loading)).toBeInTheDocument();
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  });

  it("still lets the user log in when the plugin fails", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    open("", { "landing.offer": () => Promise.reject(new Error("gone")) });
    expect(await heading("Log in")).toBeInTheDocument();
    expect(link("Log in")).toHaveAttribute("href", "/api/v1/login");
  });
});

describe("a login that failed at the provider", () => {
  it("explains a known code and retries the login", async () => {
    const assign = vi
      .spyOn(window.location, "assign")
      .mockImplementation(() => undefined);
    const { user } = open("?code=INF");
    expect(
      await screen.findByText("This invitation is invalid or has expired."),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(assign).toHaveBeenCalledWith("/api/v1/login");
  });

  it.each([
    "?code=%3Cb%3Ecall+555%3C%2Fb%3E",
    "?code=constructor",
    "?error=access_denied&error_description=call+555",
  ])("never shows the URL's own text (%s)", async (query) => {
    open(query);
    expect(
      await screen.findByText("We could not log you in."),
    ).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent("555");
  });
});

describe("accessibility", () => {
  it.each([
    "light",
    "dark",
    "unstract",
  ] as const)("both screens pass the scan in %s", async (theme) => {
    const { container, user } = open(
      "?selectedProduct=unstract&code=USR",
      { "landing.offer": offering(FULL) },
      theme,
    );
    await heading("Log in");
    await expect(container).toHaveNoA11yViolations();
    await user.click(link("Sign up"));
    await heading("Create your account");
    await expect(container).toHaveNoA11yViolations();
  });
});
