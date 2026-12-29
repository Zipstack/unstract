import { act, screen, waitFor, within } from "@testing-library/react";
import type { ResourceContextBarProps } from "@v1/components/patterns/resource-list";
import { ConfirmHost } from "@v1/components/ui/dialog";
import type { CapabilityKey } from "@v1/lib/permissions";
import {
  apiPath,
  DEFAULT_SESSION,
  expectNoA11yViolations,
  HttpResponse,
  http,
  makeSession,
  mockApi,
  renderV1,
  type TestSession,
} from "@v1/test";
import {
  connectorProviders,
  connectorRows,
  gdriveDetail,
  gdriveSchema,
  llmProviders,
  llmRows,
  openaiDetail,
  openaiSchema,
} from "@v1/test/fixtures/profiles";
import type { JSX } from "react";
import { useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GroupedProfiles } from "./GroupedProfiles";
import { ProfileList } from "./ProfileList";
import type { ProfileTarget } from "./types";

const LLM: ProfileTarget = { kind: "adapter", adapterType: "LLM" };
// A confirm ignores answers in its first 400 ms; only Date is faked to pass it.
const passGuard = () => act(() => vi.setSystemTime(Date.now() + 400));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
});
afterEach(() => {
  vi.useRealTimers();
});

function api(
  session: TestSession,
  allowed: readonly CapabilityKey[] = [
    "create_llm_adapters",
    "create_connectors",
  ],
) {
  const path = (p: `/${string}`) => apiPath(session, p);
  const deletes: string[] = [];
  mockApi(
    http.get(path("/organization/capabilities/"), () =>
      HttpResponse.json({
        capabilities: (
          [
            "create_llm_adapters",
            "create_connectors",
            "create_other_adapters",
          ] as const
        ).map((key) => ({ key, allowed_for_me: allowed.includes(key) })),
      }),
    ),
    http.get(path("/adapter/"), () => HttpResponse.json(llmRows)),
    http.get(path("/supported_adapters/"), () =>
      HttpResponse.json(llmProviders),
    ),
    http.get(path("/adapter_schema/"), () => HttpResponse.json(openaiSchema)),
    http.get(path("/adapter/a1/"), () => HttpResponse.json(openaiDetail)),
    http.delete(path("/adapter/:id/"), ({ params }) => {
      deletes.push(String(params.id));
      return new HttpResponse(null, { status: 204 });
    }),
    http.get(path("/connector/"), () =>
      HttpResponse.json([
        ...connectorRows,
        {
          ...connectorRows[0],
          id: "c9",
          connector_mode: "MANUAL_REVIEW",
          connector_name: "hitl",
        },
      ]),
    ),
    http.get(path("/supported_connectors/"), () =>
      HttpResponse.json(connectorProviders),
    ),
    http.get(path("/connector_schema/"), () => HttpResponse.json(gdriveSchema)),
    http.get(path("/connector/c1/"), () => HttpResponse.json(gdriveDetail)),
  );
  return { path, deletes };
}

function renderList(
  target: ProfileTarget = LLM,
  session: TestSession = DEFAULT_SESSION,
  route = "/",
) {
  return renderV1(
    <>
      <ProfileList
        target={target}
        title={target.kind === "adapter" ? "LLMs" : "Connectors"}
        contextBar={Bar}
      />
      <ConfirmHost />
      <Location />
    </>,
    { session, route, userEventOptions: { advanceTimers: () => undefined } },
  );
}

function Bar({ title, actions }: ResourceContextBarProps): JSX.Element {
  return (
    <div>
      <h1>{title}</h1>
      {actions}
    </div>
  );
}

function Location(): JSX.Element {
  return <output data-testid="location">{useLocation().search}</output>;
}

describe("ProfileList", () => {
  it("lists profiles with their test status, and offers Add with the capability", async () => {
    api(DEFAULT_SESSION);
    renderList();
    const table = await screen.findByRole("table", { name: "LLMs" });
    expect(await within(table).findByText("gpt prod")).toBeInTheDocument();
    expect(within(table).getByText("Never tested")).toBeInTheDocument();
    expect(within(table).getAllByText("OpenAI").length).toBeGreaterThan(0);
    expect(
      await screen.findByRole("button", { name: "New LLM profile" }),
    ).toBeInTheDocument();
    await expectNoA11yViolations(document.body);
  });

  it("removes Add without the capability", async () => {
    api(DEFAULT_SESSION, []);
    renderList();
    await screen.findByText("gpt prod");
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "New LLM profile" }),
      ).not.toBeInTheDocument(),
    );
  });

  it("removes Edit and Delete on a profile a member does not own", async () => {
    const member = makeSession({ role: "user" });
    api(member);
    const { user } = renderList(LLM, member);
    await user.click(
      await screen.findByRole("button", { name: "Actions for gpt prod" }),
    );
    expect(
      await screen.findByRole("menuitem", { name: "Edit" }),
    ).toBeInTheDocument();
    await user.keyboard("{Escape}");
    // Both actions are removed; the table disables a kebab with nothing in it.
    expect(
      screen.getByRole("button", { name: "Actions for claude shared" }),
    ).toBeDisabled();
  });

  it("opens the drawer with the configuration, secrets hidden, and edits from it", async () => {
    api(DEFAULT_SESSION);
    const { user } = renderList();
    await user.click(await screen.findByText("gpt prod"));
    const drawer = await screen.findByTestId("resource-drawer");
    expect(within(drawer).getByText("Connected")).toBeInTheDocument();
    expect(
      await within(drawer).findByText("Stored encrypted"),
    ).toBeInTheDocument();
    expect(within(drawer).queryByText("sk-secret")).not.toBeInTheDocument();
    expect(within(drawer).getByText("gpt-4o")).toBeInTheDocument();
    await user.click(
      within(drawer).getByRole("button", { name: "Edit LLM profile" }),
    );
    expect(
      await screen.findByRole("dialog", { name: "Edit gpt prod" }),
    ).toBeInTheDocument();
  });

  it("shows only the provider in the drawer to someone who may not edit", async () => {
    const member = makeSession({ role: "user" });
    api(member);
    const { user } = renderList(LLM, member);
    await user.click(await screen.findByText("claude shared"));
    const drawer = await screen.findByTestId("resource-drawer");
    expect(within(drawer).getAllByText("Anthropic").length).toBeGreaterThan(0);
    expect(
      within(drawer).queryByRole("button", { name: /Edit|Delete/ }),
    ).not.toBeInTheDocument();
  });

  it("deletes after the destructive confirm", async () => {
    const { deletes } = api(DEFAULT_SESSION);
    const { user } = renderList();
    await user.click(
      await screen.findByRole("button", { name: "Actions for gpt prod" }),
    );
    await user.click(
      await screen.findByRole("menuitem", { name: "Delete LLM profile" }),
    );
    const confirmDialog = await screen.findByRole("alertdialog", {
      name: "Delete “gpt prod”?",
    });
    expect(confirmDialog).toHaveTextContent("This cannot be undone.");
    passGuard();
    await user.click(
      within(confirmDialog).getByRole("button", { name: "Delete LLM profile" }),
    );
    await waitFor(() => expect(deletes).toEqual(["a1"]));
  });

  it("does not refetch a profile deleted from its drawer", async () => {
    const { path, deletes } = api(DEFAULT_SESSION);
    let detailReads = 0;
    mockApi(
      http.get(path("/adapter/a1/"), () => {
        detailReads += 1;
        return deletes.length > 0
          ? HttpResponse.json({ detail: "Not found." }, { status: 404 })
          : HttpResponse.json(openaiDetail);
      }),
    );
    const { user } = renderList();
    await user.click(await screen.findByText("gpt prod"));
    const drawer = await screen.findByTestId("resource-drawer");
    await within(drawer).findByText("Stored encrypted");
    const readsBefore = detailReads;
    await user.click(
      within(drawer).getByRole("button", { name: "Delete LLM profile" }),
    );
    const confirmDialog = await screen.findByRole("alertdialog", {
      name: "Delete “gpt prod”?",
    });
    passGuard();
    await user.click(
      within(confirmDialog).getByRole("button", { name: "Delete LLM profile" }),
    );
    await waitFor(() => expect(deletes).toEqual(["a1"]));
    await waitFor(() =>
      expect(screen.queryByTestId("resource-drawer")).not.toBeInTheDocument(),
    );
    expect(detailReads).toBe(readsBefore);
  });

  it("shows the server's reason in the blocked confirm when the profile is in use", async () => {
    const { path, deletes } = api(DEFAULT_SESSION);
    mockApi(
      http.delete(path("/adapter/a1/"), () => {
        deletes.push("refused");
        return HttpResponse.json(
          {
            type: "client_error",
            errors: [
              {
                code: "error",
                detail:
                  "Cannot delete 'gpt prod'. It is used in a workflow or a prompt studio project",
                attr: null,
              },
            ],
          },
          { status: 409 },
        );
      }),
    );
    const { user } = renderList();
    await user.click(await screen.findByText("gpt prod"));
    const drawer = await screen.findByTestId("resource-drawer");
    await user.click(
      within(drawer).getByRole("button", { name: "Delete LLM profile" }),
    );
    passGuard();
    await user.click(
      within(
        await screen.findByRole("alertdialog", { name: "Delete “gpt prod”?" }),
      ).getByRole("button", { name: "Delete LLM profile" }),
    );
    const blocked = await screen.findByRole("alertdialog", {
      name: "“gpt prod” can't be deleted",
    });
    expect(blocked).toHaveTextContent(
      "Cannot delete 'gpt prod'. It is used in a workflow or a prompt studio project",
    );
    expect(deletes).toEqual(["refused"]);
    passGuard();
    await user.click(
      within(blocked)
        .getAllByRole("button", { name: "Close" })
        .at(-1) as HTMLElement,
    );
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
  });

  it("keeps the confirm open with the error when the delete fails otherwise", async () => {
    const { path } = api(DEFAULT_SESSION);
    mockApi(
      http.delete(path("/adapter/a1/"), () =>
        HttpResponse.json(
          {
            type: "server_error",
            errors: [{ code: "e", detail: "Database unavailable", attr: null }],
          },
          { status: 500 },
        ),
      ),
    );
    const { user } = renderList();
    await user.click(
      await screen.findByRole("button", { name: "Actions for gpt prod" }),
    );
    await user.click(
      await screen.findByRole("menuitem", { name: "Delete LLM profile" }),
    );
    const confirmDialog = await screen.findByRole("alertdialog");
    passGuard();
    await user.click(
      within(confirmDialog).getByRole("button", { name: "Delete LLM profile" }),
    );
    expect(await within(confirmDialog).findByRole("alert")).toBeInTheDocument();
    expect(confirmDialog).toBeInTheDocument();
  });

  it("searches through the URL, keeping the list's own parameters", async () => {
    api(DEFAULT_SESSION);
    const { user } = renderList();
    await screen.findByText("gpt prod");
    await user.type(
      screen.getByRole("searchbox", { name: /Search/ }),
      "claude{Enter}",
    );
    await waitFor(() =>
      expect(screen.queryByText("gpt prod")).not.toBeInTheDocument(),
    );
    expect(screen.getByText("claude shared")).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("q=claude");
  });

  it("opens a profile's drawer from a link", async () => {
    api(DEFAULT_SESSION);
    renderList(LLM, DEFAULT_SESSION, "/?id=a1");
    const drawer = await screen.findByTestId("resource-drawer");
    expect(
      await within(drawer).findByText("Stored encrypted"),
    ).toBeInTheDocument();
    expect(within(drawer).getByText("gpt-4o")).toBeInTheDocument();
  });

  it("groups by provider, A–Z with counts", async () => {
    const profile = (id: string, name: string, providerId: string) => ({
      id,
      name,
      providerId,
      icon: "",
      testStatus: "connected" as const,
      testedAt: null,
      createdByEmail: null,
      createdAt: "2026-11-01T10:00:00Z",
      modifiedAt: "2026-11-01T10:00:00Z",
    });
    const profiles = [
      profile("a1", "gpt prod", "openai|1"),
      profile("a2", "claude shared", "anthropic|2"),
    ];
    renderV1(
      <GroupedProfiles
        profiles={profiles}
        providerName={(id) =>
          id.startsWith("openai") ? "OpenAI" : "Anthropic"
        }
        onOpen={() => undefined}
        plural="profiles"
      />,
    );
    const grouped = await screen.findByTestId("grouped-profiles");
    const headings = within(grouped)
      .getAllByRole("heading")
      .map((h) => h.textContent);
    expect(headings).toEqual(["Anthropic", "OpenAI"]);
    expect(within(grouped).getAllByText("1 profile")).toHaveLength(2);
    expect(
      within(grouped).getByRole("table", { name: "OpenAI" }),
    ).toHaveTextContent("gpt prod");
  });

  it("lists file system and database connectors only", async () => {
    api(DEFAULT_SESSION);
    renderList({ kind: "connector" });
    expect(await screen.findByText("drive in")).toBeInTheDocument();
    expect(screen.queryByText("hitl")).not.toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "New connector" }),
    ).toBeInTheDocument();
  });

  it("shows a load failure with retry", async () => {
    const { path } = api(DEFAULT_SESSION);
    mockApi(
      http.get(path("/adapter/"), () => HttpResponse.json({}, { status: 500 })),
    );
    renderList();
    expect(await screen.findByText("Could not load LLMs")).toBeInTheDocument();
  });

  it("lets any member delete a provisioned adapter, and no one edit it", async () => {
    const member = makeSession({ role: "user" });
    const { path } = api(member);
    mockApi(
      http.get(path("/adapter/"), () =>
        HttpResponse.json([
          {
            ...llmRows[1],
            adapter_name: "unstract llm",
            is_friction_less: true,
          },
          { ...llmRows[0], adapter_name: "retired", is_deprecated: true },
        ]),
      ),
    );
    const { user } = renderList(LLM, member);
    await user.click(
      await screen.findByRole("button", { name: "Actions for unstract llm" }),
    );
    expect(
      await screen.findByRole("menuitem", { name: "Delete LLM profile" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("menuitem", { name: "Edit" }),
    ).not.toBeInTheDocument();
    await user.keyboard("{Escape}");
    await user.click(
      screen.getByRole("button", { name: "Actions for retired" }),
    );
    expect(
      await screen.findByRole("menuitem", { name: "Delete LLM profile" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("menuitem", { name: "Edit" }),
    ).not.toBeInTheDocument();
  });

  it("hides credentials not marked as passwords in the drawer", async () => {
    const { path } = api(DEFAULT_SESSION);
    mockApi(
      http.get(path("/adapter_schema/"), () =>
        HttpResponse.json({
          json_schema: {
            ...openaiSchema.json_schema,
            properties: {
              ...(openaiSchema.json_schema.properties as object),
              json_credentials: { type: "string", title: "Credentials" },
              max_tokens: { type: "number", title: "Maximum Output Tokens" },
            },
          },
        }),
      ),
      http.get(path("/adapter/a1/"), () =>
        HttpResponse.json({
          ...openaiDetail,
          adapter_metadata: {
            ...openaiDetail.adapter_metadata,
            json_credentials: '{"private_key":"pk"}',
            max_tokens: 4096,
          },
        }),
      ),
    );
    const { user } = renderList();
    await user.click(await screen.findByText("gpt prod"));
    const drawer = await screen.findByTestId("resource-drawer");
    expect(await within(drawer).findAllByText("Stored encrypted")).toHaveLength(
      2,
    );
    expect(within(drawer).queryByText(/private_key/)).not.toBeInTheDocument();
    // A token count is not a token.
    expect(within(drawer).getByText("4096")).toBeInTheDocument();
  });

  it("lists an object's own settings in the drawer, secrets still hidden, hidden fields never", async () => {
    const { path } = api(DEFAULT_SESSION);
    mockApi(
      http.get(path("/adapter_schema/"), () =>
        HttpResponse.json({
          json_schema: {
            ...openaiSchema.json_schema,
            properties: {
              ...(openaiSchema.json_schema.properties as object),
              proxy: {
                type: "object",
                title: "Proxy",
                properties: {
                  host: { type: "string", title: "Host" },
                  password: {
                    type: "string",
                    title: "Proxy password",
                    format: "password",
                  },
                },
              },
              region_hint: {
                type: "string",
                title: "Region hint",
                "ui:widget": "hidden",
              },
              // A credential by its own name: everything inside it is one.
              service_credentials: {
                type: "object",
                title: "Service account",
                properties: { tenant: { type: "string", title: "Tenant" } },
              },
            },
          },
        }),
      ),
      http.get(path("/adapter/a1/"), () =>
        HttpResponse.json({
          ...openaiDetail,
          adapter_metadata: {
            ...openaiDetail.adapter_metadata,
            proxy: { host: "proxy.internal", password: "hunter2" },
            region_hint: "eu",
            service_credentials: { tenant: "tenant-42" },
          },
        }),
      ),
    );
    const { user } = renderList();
    await user.click(await screen.findByText("gpt prod"));
    const drawer = await screen.findByTestId("resource-drawer");
    expect(await within(drawer).findByText("Proxy · Host")).toBeInTheDocument();
    expect(within(drawer).getByText("proxy.internal")).toBeInTheDocument();
    expect(
      within(drawer).getByText("Proxy · Proxy password"),
    ).toBeInTheDocument();
    expect(within(drawer).queryByText(/hunter2/)).not.toBeInTheDocument();
    expect(within(drawer).queryByText("Region hint")).not.toBeInTheDocument();
    expect(
      within(drawer).getByText("Service account · Tenant"),
    ).toBeInTheDocument();
    expect(within(drawer).queryByText("tenant-42")).not.toBeInTheDocument();
  });

  it("hides the password inside a connection URL in the drawer", async () => {
    const { path } = api(DEFAULT_SESSION);
    mockApi(
      http.get(path("/adapter_schema/"), () =>
        HttpResponse.json({
          json_schema: {
            ...openaiSchema.json_schema,
            properties: {
              ...(openaiSchema.json_schema.properties as object),
              connection_url: { type: "string", title: "Connection URL" },
            },
          },
        }),
      ),
      http.get(path("/adapter/a1/"), () =>
        HttpResponse.json({
          ...openaiDetail,
          adapter_metadata: {
            ...openaiDetail.adapter_metadata,
            connection_url: "postgresql://admin:hunter2@db:5432/app",
          },
        }),
      ),
    );
    const { user } = renderList();
    await user.click(await screen.findByText("gpt prod"));
    const drawer = await screen.findByTestId("resource-drawer");
    expect(
      await within(drawer).findByText("postgresql://admin:••••@db:5432/app"),
    ).toBeInTheDocument();
    expect(within(drawer).queryByText(/hunter2/)).not.toBeInTheDocument();
  });
});
