import { act, screen, waitFor, within } from "@testing-library/react";
import { Toaster } from "@v1/components/ui/feedback";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { defaultKeys } from "@v1/services/defaults";
import {
  apiPath,
  DEFAULT_SESSION,
  delay,
  HttpResponse,
  http,
  mockApi,
  renderV1,
} from "@v1/test";
import {
  type PlatformFixture,
  platformHandlers,
} from "@v1/test/fixtures/platform";
import { describe, expect, it } from "vitest";
import { DefaultsTab } from "./DefaultsTab";
import { profileFacts, providerNames, usageText } from "./slots";

const ALL_SET = {
  default_llm_adapter: "llm-1",
  default_embedding_adapter: "emb-1",
  default_vector_db_adapter: "vdb-1",
  default_x2text_adapter: "x2t-1",
};

type Handler = Parameters<typeof mockApi>[0];

/** `overrides` win over the fixture's handlers. */
function setup(options: PlatformFixture = {}, overrides: Handler[] = []) {
  const seen: string[] = [];
  mockApi(...platformHandlers(DEFAULT_SESSION, { ...options, seen }));
  mockApi(...overrides);
  const view = renderV1(
    <>
      <DefaultsTab />
      <Toaster />
    </>,
  );
  return { ...view, seen };
}

const row = (slot: string) => screen.findByTestId(`platform-default-${slot}`);

describe("all four set", () => {
  it("shows each default's profile, provider · model and use, with Change", async () => {
    const { container } = setup({ defaults: ALL_SET });
    const llm = await row("llm");
    expect(
      within(llm).getByRole("heading", { name: "Default LLM" }),
    ).toBeVisible();
    expect(within(llm).getByText("azure-gpt-4o")).toBeVisible();
    // The provider's name comes from the catalogue.
    expect(await within(llm).findByText("Azure OpenAI · gpt-4o")).toBeVisible();
    expect(within(llm).getByText("used in 23 places")).toBeVisible();
    expect(within(llm).getByRole("button", { name: "Change" })).toBeVisible();
    expect(
      within(await row("x2text")).getByText("llm-whisperer-v2"),
    ).toBeVisible();
    expect(screen.queryByTestId(STATE_TEST_IDS.empty)).toBeNull();
    await expect(container).toHaveNoA11yViolations();
  });
});

describe("none set", () => {
  it("says so, and each card offers Choose", async () => {
    setup({ defaults: {} });
    expect(
      await screen.findByText("None of the four defaults is set"),
    ).toBeVisible();
    for (const slot of ["llm", "embedding", "vector_db", "x2text"]) {
      const card = await row(slot);
      expect(card).toHaveAttribute("data-state", "unset");
      expect(within(card).getByText("Not set")).toBeVisible();
      expect(
        within(card).getByRole("button", { name: "Choose" }),
      ).toBeVisible();
    }
  });

  it("does not say so when only some are unset", async () => {
    setup({ defaults: { default_llm_adapter: "llm-1" } });
    await row("llm");
    expect(screen.queryByText("None of the four defaults is set")).toBeNull();
    expect(await row("embedding")).toHaveAttribute("data-state", "unset");
  });
});

describe("a default that is no longer available", () => {
  it("is called out, and the card offers Pick a new one", async () => {
    setup({ defaults: { ...ALL_SET, default_vector_db_adapter: "gone" } });
    expect(
      await screen.findByText("The default vector DB no longer exists"),
    ).toBeVisible();
    const card = await row("vector_db");
    expect(card).toHaveAttribute("data-state", "missing");
    expect(within(card).getByText("No longer available")).toBeVisible();
    expect(
      within(card).getByRole("button", { name: "Pick a new one" }),
    ).toBeVisible();
  });
});

describe("changing a default", () => {
  it("lists the profiles of its type, marks the current one and disables deprecated ones", async () => {
    const { user, container } = setup({ defaults: ALL_SET });
    await user.click(
      within(await row("llm")).getByRole("button", { name: "Change" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Change the default LLM",
    });
    expect(
      within(dialog).getByText(
        "New prompts will run against this model until someone picks another. Existing prompts keep the model they use.",
      ),
    ).toBeVisible();
    const current = within(dialog).getByRole("radio", { name: /azure-gpt-4o/ });
    expect(current).toBeChecked();
    expect(
      within(dialog).getByText("Azure OpenAI · gpt-4o · current default"),
    ).toBeVisible();
    expect(
      within(dialog).getByText("anthropic · claude-sonnet · used in 1 place"),
    ).toBeVisible();
    expect(
      within(dialog).getByRole("radio", { name: /old-palm \(deprecated\)/ }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Set as default" }),
    ).toBeDisabled();
    await expect(container.ownerDocument.body).toHaveNoA11yViolations();
  });

  it("sets only that slot, refreshes the card and says so", async () => {
    const { user, seen } = setup({ defaults: ALL_SET });
    await user.click(
      within(await row("llm")).getByRole("button", { name: "Change" }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: /claude/ }));
    await user.click(
      within(dialog).getByRole("button", { name: "Set as default" }),
    );
    expect(await screen.findByText("Default LLM set to claude")).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(seen).toContain(
      `POST /api/v1/unstract/org-1/adapter/default_triad/ {"llm_default":"llm-2"}`,
    );
    // The triad is read again after the save, and the card shows the new one.
    expect(
      seen.filter(
        (s) => s === "GET /api/v1/unstract/org-1/adapter/default_triad/",
      ),
    ).toHaveLength(2);
    expect(await within(await row("llm")).findByText("claude")).toBeVisible();
  });

  it("keeps the picker open with the server's reason when the save fails", async () => {
    const { user } = setup({ defaults: ALL_SET });
    mockApi(
      http.post(apiPath(DEFAULT_SESSION, "/adapter/default_triad/"), () =>
        HttpResponse.json(
          {
            type: "client_error",
            errors: [{ code: "x", detail: "Invalid adapter id", attr: null }],
          },
          { status: 400 },
        ),
      ),
    );
    await user.click(
      within(await row("llm")).getByRole("button", { name: "Change" }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: /claude/ }));
    await user.click(
      within(dialog).getByRole("button", { name: "Set as default" }),
    );
    expect(await within(dialog).findByText("Invalid adapter id")).toBeVisible();
    expect(screen.getByRole("dialog")).toBeVisible();
  });

  it("searches a long list by name or provider", async () => {
    const many = Array.from({ length: 10 }, (_, i) => ({
      id: `v-${i}`,
      adapter_id: i === 3 ? "pinecone|1" : "qdrant|1",
      adapter_name: `store-${i}`,
      adapter_type: "VECTOR_DB" as const,
      description: null,
      icon: "",
      created_at: "",
      modified_at: "",
      used_in_count: 0,
    }));
    const { user } = setup({
      defaults: {},
      candidates: { VECTOR_DB: many },
    });
    await user.click(
      within(await row("vector_db")).getByRole("button", { name: "Choose" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getAllByRole("radio")).toHaveLength(10);
    const search = within(dialog).getByRole("searchbox", {
      name: "Search vector DB profiles",
    });
    await user.type(search, "pinecone");
    expect(within(dialog).getAllByRole("radio")).toHaveLength(1);
    expect(
      within(dialog).getByRole("radio", { name: /store-3/ }),
    ).toBeVisible();
    await user.clear(search);
    await user.type(search, "nothing");
    expect(
      within(dialog).getByText("No profile matches “nothing”."),
    ).toBeVisible();
  });

  it("offers a new profile when there are none of the type and the user may add one", async () => {
    const { user } = setup({
      defaults: {},
      candidates: { EMBEDDING: [] },
      capabilities: [{ key: "create_other_adapters", allowed_for_me: true }],
    });
    await user.click(
      within(await row("embedding")).getByRole("button", { name: "Choose" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByText("You have no embedding profiles yet."),
    ).toBeVisible();
    await user.click(
      await within(dialog).findByRole("button", {
        name: "New embedding profile",
      }),
    );
    expect(
      await screen.findByRole("dialog", { name: "New EMBEDDING profile" }),
    ).toBeVisible();
  });

  it.each([
    ["create_llm_adapters", true],
    ["create_other_adapters", false],
  ] as const)("offers a new LLM profile with %s: %s", async (key, offered) => {
    const { user } = setup({
      defaults: {},
      candidates: { LLM: [] },
      capabilities: [{ key, allowed_for_me: true }],
    });
    await user.click(
      within(await row("llm")).getByRole("button", { name: "Choose" }),
    );
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("You have no LLM profiles yet.");
    await waitFor(() =>
      expect(
        within(dialog).queryAllByRole("button", { name: "New LLM profile" }),
      ).toHaveLength(offered ? 1 : 0),
    );
  });

  it("offers no new profile to a user the capabilities do not let add one", async () => {
    const { user } = setup({ defaults: {}, candidates: { EMBEDDING: [] } });
    await user.click(
      within(await row("embedding")).getByRole("button", { name: "Choose" }),
    );
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("You have no embedding profiles yet.");
    expect(
      within(dialog).queryByRole("button", { name: "New embedding profile" }),
    ).toBeNull();
  });
});

describe("a deprecated default", () => {
  it("still shows, says its provider is retired and offers Pick a new one", async () => {
    setup({ defaults: { ...ALL_SET, default_llm_adapter: "llm-3" } });
    const card = await row("llm");
    expect(card).toHaveAttribute("data-state", "deprecated");
    expect(within(card).getByText("old-palm")).toBeVisible();
    expect(
      within(card).getByText("Deprecated: its provider is retired"),
    ).toBeVisible();
    expect(
      within(card).getByRole("button", { name: "Pick a new one" }),
    ).toBeVisible();
  });
});

describe("loading and errors", () => {
  it("shows a skeleton while the profiles load", async () => {
    setup({ defaults: ALL_SET }, [
      http.get(apiPath(DEFAULT_SESSION, "/adapter/"), async () => {
        await delay("infinite");
        return HttpResponse.json([]);
      }),
    ]);
    expect(await screen.findByTestId(STATE_TEST_IDS.loading)).toBeVisible();
  });

  it("keeps the rows when a later refetch of the profiles fails", async () => {
    let fail = false;
    const { queryClient } = setup({ defaults: ALL_SET }, [
      http.get(apiPath(DEFAULT_SESSION, "/adapter/"), () =>
        fail
          ? HttpResponse.json(
              {
                type: "server_error",
                errors: [{ code: "e", detail: "Boom", attr: null }],
              },
              { status: 500 },
            )
          : HttpResponse.json([]),
      ),
    ]);
    expect(await row("llm")).toBeVisible();
    fail = true;
    await act(() => queryClient.refetchQueries());
    await waitFor(() =>
      expect(
        queryClient
          .getQueryCache()
          .findAll({ queryKey: defaultKeys.candidates("LLM") })[0]?.state
          .status,
      ).toBe("error"),
    );
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(screen.getByTestId("platform-default-llm")).toBeVisible();
    expect(screen.queryByTestId(STATE_TEST_IDS.error)).toBeNull();
  });

  it("shows the error with Retry when a profile list fails", async () => {
    let fail = true;
    const { user } = setup({ defaults: {} }, [
      http.get(apiPath(DEFAULT_SESSION, "/adapter/"), () =>
        fail
          ? HttpResponse.json(
              {
                type: "server_error",
                errors: [{ code: "e", detail: "Boom", attr: null }],
              },
              { status: 500 },
            )
          : HttpResponse.json([]),
      ),
    ]);
    const alert = await screen.findByTestId(STATE_TEST_IDS.error);
    expect(within(alert).getByText("Boom")).toBeVisible();
    fail = false;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("None of the four defaults is set"),
    ).toBeVisible();
  });
});

describe("slots helpers", () => {
  it("falls back to the provider key when the catalogue has no name", () => {
    const name = providerNames(undefined);
    expect(name("ollama|1")).toBe("ollama");
    expect(
      profileFacts(
        {
          id: "x",
          adapter_id: "ollama|1",
          adapter_name: "x",
          adapter_type: "LLM",
          description: null,
          icon: "",
          created_at: "",
          modified_at: "",
          used_in_count: 0,
        },
        name,
      ),
    ).toBe("ollama");
  });

  it("words use", () => {
    expect(usageText(0)).toBe("not used yet");
    expect(usageText(1)).toBe("used in 1 place");
    expect(usageText(4)).toBe("used in 4 places");
  });
});
