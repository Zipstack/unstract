import { act, screen, waitFor, within } from "@testing-library/react";
import { ConfirmHost } from "@v1/components/ui/dialog";
import {
  apiPath,
  DEFAULT_SESSION,
  expectNoA11yViolations,
  HttpResponse,
  http,
  mockApi,
  renderV1,
} from "@v1/test";
import {
  connectorProviders,
  GDRIVE_ID,
  gdriveDetail,
  gdriveSchema,
  llmProviders,
  MINIO_ID,
  minioSchema,
  OPENAI_ID,
  openaiDetail,
  openaiSchema,
} from "@v1/test/fixtures/profiles";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProfileFlowDialog } from "./ProfileFlowDialog";
import type { ProfileTarget } from "./types";
import { OAUTH_CURRENT_CONNECTOR, oauthStatusKey } from "./useOAuthSignIn";

const path = (p: `/${string}`) => apiPath(DEFAULT_SESSION, p);
const LLM: ProfileTarget = { kind: "adapter", adapterType: "LLM" };
const CONNECTOR: ProfileTarget = { kind: "connector" };

function adapterApi() {
  const calls: { test: unknown[]; create: unknown[]; update: unknown[] } = {
    test: [],
    create: [],
    update: [],
  };
  mockApi(
    http.get(path("/supported_adapters/"), ({ request }) => {
      expect(new URL(request.url).searchParams.get("adapter_type")).toBe("LLM");
      return HttpResponse.json(llmProviders);
    }),
    http.get(path("/adapter_schema/"), () => HttpResponse.json(openaiSchema)),
    http.post(path("/test_adapters/"), async ({ request }) => {
      calls.test.push(await request.json());
      return HttpResponse.json({ is_valid: true });
    }),
    http.post(path("/adapter/"), async ({ request }) => {
      calls.create.push(await request.json());
      return HttpResponse.json(openaiDetail, { status: 201 });
    }),
    http.get(path("/adapter/a1/"), () => HttpResponse.json(openaiDetail)),
    http.patch(path("/adapter/a1/"), async ({ request }) => {
      calls.update.push(await request.json());
      return HttpResponse.json(openaiDetail);
    }),
  );
  return calls;
}

function renderDialog(
  props: Partial<Parameters<typeof ProfileFlowDialog>[0]> = {},
) {
  const onOpenChange = vi.fn();
  const onSaved = vi.fn();
  const view = renderV1(
    <ProfileFlowDialog
      target={LLM}
      open
      onOpenChange={onOpenChange}
      onSaved={onSaved}
      {...props}
    />,
  );
  return { ...view, onOpenChange, onSaved };
}

describe("ProfileFlowDialog: add an adapter", () => {
  it("lists providers without No Op, searches, and opens the chosen provider's form", async () => {
    adapterApi();
    const { user } = renderDialog();
    const dialog = await screen.findByRole("dialog", {
      name: "New LLM profile",
    });
    expect(
      await within(dialog).findByText("Step 1 of 2 · choose a provider"),
    ).toBeInTheDocument();
    expect(within(dialog).queryByText(/No Op/)).not.toBeInTheDocument();
    expect(
      within(dialog).getByText("2 providers available"),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByRole("heading", { name: "Popular" }),
    ).toBeInTheDocument();

    await user.type(
      within(dialog).getByRole("searchbox", { name: "Search providers" }),
      "anth",
    );
    expect(
      within(dialog).queryByRole("heading", { name: "Popular" }),
    ).not.toBeInTheDocument();
    expect(
      within(dialog).queryByRole("button", { name: "OpenAI" }),
    ).not.toBeInTheDocument();
    await user.clear(
      within(dialog).getByRole("searchbox", { name: "Search providers" }),
    );
    await user.type(
      within(dialog).getByRole("searchbox", { name: "Search providers" }),
      "zzz",
    );
    expect(
      within(dialog).getByText("No provider matches “zzz”."),
    ).toBeInTheDocument();
    await user.clear(
      within(dialog).getByRole("searchbox", { name: "Search providers" }),
    );

    await user.click(
      within(dialog).getAllByRole("button", { name: "OpenAI" })[0],
    );
    expect(
      await screen.findByRole("dialog", { name: "New OpenAI LLM profile" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("API Key *")).toHaveAttribute(
      "type",
      "password",
    );
    expect(screen.getByLabelText("Model")).toHaveValue("gpt-4o");
  });

  it("tests the unsaved settings with the name inside the metadata, then saves", async () => {
    const calls = adapterApi();
    const { user, onSaved, onOpenChange } = renderDialog({
      providerId: OPENAI_ID,
    });
    await user.type(await screen.findByLabelText("Name *"), "my gpt");
    await user.type(screen.getByLabelText("API Key *"), "sk-1");
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(calls.test).toEqual([
      {
        adapter_id: OPENAI_ID,
        adapter_type: "LLM",
        adapter_metadata: {
          adapter_name: "my gpt",
          api_key: "sk-1",
          model: "gpt-4o",
        },
      },
    ]);

    // Changing a setting drops the result it no longer describes.
    await user.type(screen.getByLabelText("Model"), "-mini");
    expect(screen.queryByText("Connected")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save LLM profile" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(calls.create).toEqual([
      {
        adapter_id: OPENAI_ID,
        adapter_type: "LLM",
        adapter_name: "my gpt",
        adapter_metadata: {
          adapter_name: "my gpt",
          api_key: "sk-1",
          model: "gpt-4o-mini",
        },
      },
    ]);
    expect(onSaved.mock.calls[0][0]).toMatchObject({
      id: "a1",
      name: "gpt prod",
    });
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("allows saving without a test", async () => {
    const calls = adapterApi();
    const { user, onSaved } = renderDialog({ providerId: OPENAI_ID });
    await user.type(await screen.findByLabelText("Name *"), "n");
    await user.type(screen.getByLabelText("API Key *"), "k");
    await user.click(screen.getByRole("button", { name: "Save LLM profile" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(calls.test).toHaveLength(0);
  });

  it("blocks test and save on missing required fields", async () => {
    const calls = adapterApi();
    const { user } = renderDialog({ providerId: OPENAI_ID });
    await user.click(
      await screen.findByRole("button", { name: "Test connection" }),
    );
    expect(screen.getByText("API Key is required.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save LLM profile" }));
    expect(calls.test).toHaveLength(0);
    expect(calls.create).toHaveLength(0);
  });

  it("shows a fenced test cause as plain text", async () => {
    adapterApi();
    mockApi(
      http.post(path("/test_adapters/"), () =>
        HttpResponse.json(
          {
            type: "client_error",
            errors: [
              {
                code: "error",
                detail: "Error from S3: ```\n[Errno 78] Wrong endpoint.\n```",
                attr: null,
              },
            ],
          },
          { status: 400 },
        ),
      ),
    );
    const { user } = renderDialog({ providerId: OPENAI_ID });
    await user.type(await screen.findByLabelText("Name *"), "n");
    await user.type(screen.getByLabelText("API Key *"), "bad");
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      "Error from S3: [Errno 78] Wrong endpoint.",
    );
    expect(alert).not.toHaveTextContent("```");
  });

  it("shows a failed test's cause from the server", async () => {
    adapterApi();
    mockApi(
      http.post(path("/test_adapters/"), () =>
        HttpResponse.json(
          {
            type: "client_error",
            errors: [
              {
                code: "error",
                detail: "Error testing 'n'. 401 Unauthorized",
                attr: null,
              },
            ],
          },
          { status: 400 },
        ),
      ),
    );
    const { user } = renderDialog({ providerId: OPENAI_ID });
    await user.type(await screen.findByLabelText("Name *"), "n");
    await user.type(screen.getByLabelText("API Key *"), "bad");
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Connection failed");
    expect(alert).toHaveTextContent("Error testing 'n'. 401 Unauthorized");
    expect(screen.getByTestId("test-result")).toHaveTextContent(
      "Connection failed",
    );
  });

  it("reports an is_valid false reply as a failure", async () => {
    adapterApi();
    mockApi(
      http.post(path("/test_adapters/"), () =>
        HttpResponse.json({ is_valid: false }),
      ),
    );
    const { user } = renderDialog({ providerId: OPENAI_ID });
    await user.type(await screen.findByLabelText("Name *"), "n");
    await user.type(screen.getByLabelText("API Key *"), "k");
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The provider did not accept these settings.",
    );
  });

  it("puts a save's field errors on the fields and the rest above the form", async () => {
    adapterApi();
    mockApi(
      http.post(path("/adapter/"), () =>
        HttpResponse.json(
          {
            type: "validation_error",
            errors: [
              {
                code: "invalid",
                detail: "Name already used.",
                attr: "adapter_name",
              },
              {
                code: "invalid",
                detail: "Quota reached.",
                attr: "non_field_errors",
              },
            ],
          },
          { status: 400 },
        ),
      ),
    );
    const { user, onSaved } = renderDialog({ providerId: OPENAI_ID });
    await user.type(await screen.findByLabelText("Name *"), "dup");
    await user.type(screen.getByLabelText("API Key *"), "k");
    await user.click(screen.getByRole("button", { name: "Save LLM profile" }));
    expect(await screen.findByText("Name already used.")).toBeInTheDocument();
    expect(screen.getByText("Quota reached.")).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("keeps the chosen provider when its schema fails, and retries", async () => {
    adapterApi();
    let fail = true;
    mockApi(
      http.get(path("/adapter_schema/"), () =>
        fail
          ? HttpResponse.json(
              {
                type: "client_error",
                errors: [
                  { code: "e", detail: "Adapter ID is not Valid.", attr: null },
                ],
              },
              { status: 400 },
            )
          : HttpResponse.json(openaiSchema),
      ),
    );
    const { user } = renderDialog();
    await user.click(
      (await screen.findAllByRole("button", { name: "OpenAI" }))[0],
    );
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load the OpenAI form");
    expect(alert).toHaveTextContent("Adapter ID is not Valid.");
    expect(
      screen.getByRole("dialog", { name: "New OpenAI LLM profile" }),
    ).toBeInTheDocument();
    fail = false;
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByLabelText("API Key *")).toBeInTheDocument();
  });

  it("goes back to the grid from step two", async () => {
    adapterApi();
    const { user } = renderDialog();
    await user.click(
      (await screen.findAllByRole("button", { name: "OpenAI" }))[0],
    );
    await user.click(await screen.findByRole("button", { name: "Back" }));
    expect(
      await screen.findByRole("dialog", { name: "New LLM profile" }),
    ).toBeInTheDocument();
  });

  it("has no accessibility violations on either step", async () => {
    adapterApi();
    const { user } = renderDialog();
    await screen.findByRole("dialog", { name: "New LLM profile" });
    await expectNoA11yViolations(document.body);
    await user.click(screen.getAllByRole("button", { name: "OpenAI" })[0]);
    await screen.findByLabelText("API Key *");
    await expectNoA11yViolations(document.body);
  });
});

describe("ProfileFlowDialog: edit", () => {
  it("prefills the same form and saves with PATCH", async () => {
    const calls = adapterApi();
    const { user, onSaved } = renderDialog({ editId: "a1" });
    expect(
      await screen.findByRole("dialog", { name: "Edit gpt prod" }),
    ).toBeInTheDocument();
    expect(await screen.findByLabelText("Name *")).toHaveValue("gpt prod");
    expect(screen.getByLabelText("API Key *")).toHaveValue("sk-secret");
    expect(
      screen.queryByRole("button", { name: "Back" }),
    ).not.toBeInTheDocument();
    await user.clear(screen.getByLabelText("Model"));
    await user.type(screen.getByLabelText("Model"), "gpt-5");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(calls.update).toEqual([
      {
        adapter_id: OPENAI_ID,
        adapter_type: "LLM",
        adapter_name: "gpt prod",
        adapter_metadata: {
          adapter_name: "gpt prod",
          api_key: "sk-secret",
          model: "gpt-5",
        },
      },
    ]);
  });

  it("shows an error with retry when the profile cannot load", async () => {
    adapterApi();
    mockApi(
      http.get(path("/adapter/a1/"), () =>
        HttpResponse.json({}, { status: 500 }),
      ),
    );
    renderDialog({ editId: "a1" });
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not load the LLM profile",
    );
  });
});

function connectorApi() {
  const calls: {
    test: unknown[];
    create: { body: unknown; key: string | null }[];
    update: { body: unknown; key: string | null }[];
  } = {
    test: [],
    create: [],
    update: [],
  };
  mockApi(
    http.get(path("/supported_connectors/"), () =>
      HttpResponse.json(connectorProviders),
    ),
    http.get(path("/connector_schema/"), ({ request }) =>
      HttpResponse.json(
        new URL(request.url).searchParams.get("id") === GDRIVE_ID
          ? gdriveSchema
          : minioSchema,
      ),
    ),
    http.get("/api/v1/oauth/cache-key/google-oauth2", () =>
      HttpResponse.json({ cache_key: "oauth:key-1" }),
    ),
    http.post(path("/test_connectors/"), async ({ request }) => {
      calls.test.push(await request.json());
      return HttpResponse.json({ is_valid: true });
    }),
    http.post(path("/connector/"), async ({ request }) => {
      calls.create.push({
        body: await request.json(),
        key: new URL(request.url).searchParams.get("oauth-key"),
      });
      return HttpResponse.json(gdriveDetail, { status: 201 });
    }),
    http.get(path("/connector/c1/"), () => HttpResponse.json(gdriveDetail)),
    http.patch(path("/connector/c1/"), async ({ request }) => {
      calls.update.push({
        body: await request.json(),
        key: new URL(request.url).searchParams.get("oauth-key"),
      });
      return HttpResponse.json(gdriveDetail);
    }),
  );
  return calls;
}

function fakePopup() {
  const popup = { location: { href: "" }, close: vi.fn(), closed: false };
  const open = vi.fn(() => popup as unknown as Window);
  vi.stubGlobal("open", open);
  return { popup, open };
}

const signalOAuth = (status: string) =>
  act(() => {
    window.dispatchEvent(
      new StorageEvent("storage", {
        key: oauthStatusKey(GDRIVE_ID),
        newValue: status,
      }),
    );
  });

describe("ProfileFlowDialog: connectors", () => {
  it("offers only file systems and databases, with normalised names", async () => {
    connectorApi();
    renderDialog({ target: CONNECTOR });
    const dialog = await screen.findByRole("dialog", { name: "New connector" });
    expect(
      (await within(dialog).findAllByRole("button", { name: "S3 / MinIO" }))
        .length,
    ).toBeGreaterThan(0);
    expect(
      within(dialog).queryByRole("button", { name: "Manual review" }),
    ).not.toBeInTheDocument();
  });

  it("sends the name apart from the metadata", async () => {
    const calls = connectorApi();
    const { user, onSaved } = renderDialog({
      target: CONNECTOR,
      providerId: MINIO_ID,
    });
    await user.type(await screen.findByLabelText("Access key *"), "AK");
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    await screen.findByText("Connected");
    expect(calls.test).toEqual([
      { connector_id: MINIO_ID, connector_metadata: { key: "AK" } },
    ]);
    await user.click(screen.getByRole("button", { name: "Save connector" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(calls.create).toEqual([
      {
        body: {
          connector_id: MINIO_ID,
          connector_name: "S3",
          connector_metadata: { key: "AK" },
        },
        key: null,
      },
    ]);
  });

  it("puts the server's connector name error beside the Name field", async () => {
    connectorApi();
    mockApi(
      http.post(path("/connector/"), () =>
        HttpResponse.json(
          {
            type: "validation_error",
            errors: [
              {
                code: "unique",
                detail: "Name already used.",
                attr: "connector_name",
              },
            ],
          },
          { status: 400 },
        ),
      ),
    );
    const { user, onSaved } = renderDialog({
      target: CONNECTOR,
      providerId: MINIO_ID,
    });
    await user.type(await screen.findByLabelText("Access key *"), "AK");
    await user.click(screen.getByRole("button", { name: "Save connector" }));
    const name = screen.getByLabelText("Name *");
    await waitFor(() =>
      expect(name).toHaveAccessibleDescription(
        expect.stringContaining("Name already used."),
      ),
    );
    expect(screen.queryByText("Could not save")).not.toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("signs in through the popup, then tests with the key inside and saves with it in the query", async () => {
    const calls = connectorApi();
    const { popup, open } = fakePopup();
    const { user, onSaved } = renderDialog({
      target: CONNECTOR,
      providerId: GDRIVE_ID,
    });
    expect(
      await screen.findByRole("button", { name: "Save connector" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Test connection" }),
    ).toBeDisabled();

    await user.click(
      screen.getByRole("button", { name: "Sign in with Google" }),
    );
    expect(open).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(OAUTH_CURRENT_CONNECTOR)).toBe(GDRIVE_ID);
    await waitFor(() =>
      expect(popup.location.href).toBe(
        "/api/v1/oauth/login/google-oauth2?oauth-key=oauth%3Akey-1",
      ),
    );
    signalOAuth("success");
    expect(
      await screen.findByText("Signed in with Google"),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Test connection" }));
    await screen.findByText("Connected");
    expect(calls.test).toEqual([
      {
        connector_id: GDRIVE_ID,
        connector_metadata: { "oauth-key": "oauth:key-1" },
      },
    ]);
    await user.click(screen.getByRole("button", { name: "Save connector" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(calls.create[0]).toEqual({
      body: {
        connector_id: GDRIVE_ID,
        connector_name: "Google Drive",
        connector_metadata: {},
      },
      key: "oauth:key-1",
    });
  });

  it("asks to sign in again when the sign-in expires before a test or save", async () => {
    connectorApi();
    const expired = () =>
      HttpResponse.json(
        {
          type: "client_error",
          errors: [
            {
              code: "error",
              detail: "Timed out. Please re-authenticate.",
              attr: null,
            },
          ],
        },
        { status: 408 },
      );
    mockApi(
      http.post(path("/test_connectors/"), expired),
      http.patch(path("/connector/c1/"), expired),
    );
    fakePopup();
    const { user, onSaved } = renderDialog({ target: CONNECTOR, editId: "c1" });
    const signIn = async () => {
      await user.click(
        await screen.findByRole("button", { name: "Sign in with Google" }),
      );
      await waitFor(() =>
        expect(sessionStorage.getItem(OAUTH_CURRENT_CONNECTOR)).toBe(GDRIVE_ID),
      );
      signalOAuth("success");
      await screen.findByText("Signed in with Google");
    };

    await signIn();
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    expect(
      await screen.findByText("Timed out. Please re-authenticate."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Sign in with Google" }),
    ).toBeInTheDocument();

    await signIn();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(
      await screen.findByText("Timed out. Please re-authenticate."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Sign in with Google" }),
    ).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("shows an inline instruction with retry when the popup is blocked", async () => {
    connectorApi();
    const open = vi.fn(() => null);
    vi.stubGlobal("open", open);
    const { user } = renderDialog({ target: CONNECTOR, providerId: GDRIVE_ID });
    await user.click(
      await screen.findByRole("button", { name: "Sign in with Google" }),
    );
    expect(
      await screen.findByText("The sign-in window was blocked"),
    ).toBeInTheDocument();
    expect(sessionStorage.getItem(OAUTH_CURRENT_CONNECTOR)).toBeNull();
    const { popup } = fakePopup();
    await user.click(screen.getByRole("button", { name: "try again" }));
    await waitFor(() => expect(popup.location.href).toContain("oauth-key="));
  });

  it("reports a failed sign-in and one whose key cannot be fetched", async () => {
    connectorApi();
    fakePopup();
    const { user } = renderDialog({ target: CONNECTOR, providerId: GDRIVE_ID });
    await user.click(
      await screen.findByRole("button", { name: "Sign in with Google" }),
    );
    await waitFor(() =>
      expect(sessionStorage.getItem(OAUTH_CURRENT_CONNECTOR)).toBe(GDRIVE_ID),
    );
    signalOAuth("error");
    expect(await screen.findByText("Sign-in failed")).toBeInTheDocument();

    mockApi(
      http.get("/api/v1/oauth/cache-key/google-oauth2", () =>
        HttpResponse.json(
          {
            type: "server_error",
            errors: [{ code: "e", detail: "Keys not configured", attr: null }],
          },
          { status: 500 },
        ),
      ),
    );
    const { popup } = fakePopup();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(popup.close).toHaveBeenCalled());
    expect(await screen.findByText("Keys not configured")).toBeInTheDocument();
  });

  it("edits without signing in again and keeps the stored tokens", async () => {
    const calls = connectorApi();
    const { user, onSaved } = renderDialog({ target: CONNECTOR, editId: "c1" });
    const name = await screen.findByLabelText("Name of the connector *");
    expect(name).toHaveValue("drive in");
    expect(
      screen.getByRole("button", { name: "Sign in with Google" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Signed in already/)).toBeInTheDocument();
    await user.clear(name);
    await user.type(name, "drive renamed");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(calls.update).toEqual([
      {
        body: {
          connector_id: GDRIVE_ID,
          connector_name: "drive renamed",
          connector_metadata: { access_token: "tok", refresh_token: "ref" },
        },
        key: null,
      },
    ]);
  });

  it("offers no new sign-in while a save runs", async () => {
    connectorApi();
    let release: (() => void) | undefined;
    mockApi(
      http.patch(path("/connector/c1/"), async () => {
        await new Promise<void>((resolve) => {
          release = resolve;
        });
        return HttpResponse.json(gdriveDetail);
      }),
    );
    const { user, onSaved } = renderDialog({ target: CONNECTOR, editId: "c1" });
    await screen.findByLabelText("Name of the connector *");
    const signIn = screen.getByRole("button", { name: "Sign in with Google" });
    expect(signIn).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(release).toBeDefined());
    expect(signIn).toBeDisabled();
    release?.();
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
  });

  it("signs in first when an edited connector has no stored tokens", async () => {
    connectorApi();
    mockApi(
      http.get(path("/connector/c1/"), () =>
        HttpResponse.json({ ...gdriveDetail, connector_metadata: {} }),
      ),
    );
    renderDialog({ target: CONNECTOR, editId: "c1" });
    await screen.findByLabelText("Name of the connector *");
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Test connection" }),
    ).toBeDisabled();
    // It has no account, so it is not told it is signed in already.
    expect(
      screen.getByText(
        "This connector signs in with Google. A window opens for it.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Signed in already/)).not.toBeInTheDocument();
  });

  it("drops the stored sign-in when an edit switches away from OAuth", async () => {
    const calls = connectorApi();
    mockApi(
      http.get(path("/connector_schema/"), () =>
        HttpResponse.json({
          ...gdriveSchema,
          json_schema: {
            type: "object",
            required: ["connectorName"],
            properties: {
              connectorName: { type: "string", title: "Name of the connector" },
              auth_type: {
                type: "string",
                title: "Authentication Type",
                enum: ["oauth", "client_credentials"],
                enumNames: ["OAuth", "Client Credentials"],
                default: "oauth",
              },
            },
            dependencies: {
              auth_type: {
                oneOf: [
                  { properties: { auth_type: { enum: ["oauth"] } } },
                  {
                    properties: {
                      auth_type: { enum: ["client_credentials"] },
                      client_id: { type: "string", title: "Client ID" },
                    },
                    required: ["client_id"],
                  },
                ],
              },
            },
          },
        }),
      ),
      http.get(path("/connector/c1/"), () =>
        HttpResponse.json({
          ...gdriveDetail,
          connector_metadata: {
            auth_type: "oauth",
            site_url: "https://contoso.sharepoint.com/sites/x",
            access_token: "tok",
            refresh_token: "ref",
            provider: "google-oauth2",
            uid: "someone",
            // What social-auth stores beside the tokens for Azure AD.
            id_token: "eyJ.id.token",
            expires_on: 1798000000,
            first_name: "Some",
            last_name: "One",
            resource: "https://graph.microsoft.com",
          },
        }),
      ),
    );
    const { user, onSaved } = renderDialog({ target: CONNECTOR, editId: "c1" });
    await screen.findByLabelText("Name of the connector *");
    await user.click(
      screen.getByRole("combobox", { name: "Authentication Type" }),
    );
    await user.click(
      await screen.findByRole("option", { name: "Client Credentials" }),
    );
    await user.type(await screen.findByLabelText("Client ID *"), "app-id");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(calls.update).toEqual([
      {
        body: {
          connector_id: GDRIVE_ID,
          connector_name: "drive in",
          connector_metadata: {
            auth_type: "client_credentials",
            site_url: "https://contoso.sharepoint.com/sites/x",
            client_id: "app-id",
          },
        },
        key: null,
      },
    ]);
  });

  it("explains a connector with nothing to configure", async () => {
    connectorApi();
    mockApi(http.get(path("/connector_schema/"), () => HttpResponse.json({})));
    renderDialog({ target: CONNECTOR, providerId: MINIO_ID });
    expect(
      await screen.findByText("S3 / MinIO has nothing to configure here"),
    ).toBeInTheDocument();
  });
});

describe("ProfileFlowDialog: review fixes", () => {
  it("keeps nested settings and those the form cannot show when editing", async () => {
    const calls = adapterApi();
    const schema = {
      json_schema: {
        ...openaiSchema.json_schema,
        properties: {
          ...(openaiSchema.json_schema.properties as object),
          // An object the form shows, field by field.
          safety_settings: {
            type: "object",
            title: "Safety settings",
            properties: {
              hate_speech: {
                type: "string",
                title: "Hate speech",
                enum: ["BLOCK_NONE", "BLOCK_LOW_AND_ABOVE"],
                default: "BLOCK_NONE",
              },
            },
          },
          // An object with no properties: the form cannot show it.
          extra_headers: { type: "object" },
        },
      },
    };
    mockApi(
      http.get(path("/adapter_schema/"), () => HttpResponse.json(schema)),
      http.get(path("/adapter/a1/"), () =>
        HttpResponse.json({
          ...openaiDetail,
          adapter_metadata: {
            ...openaiDetail.adapter_metadata,
            safety_settings: { hate_speech: "BLOCK_LOW_AND_ABOVE" },
            extra_headers: { "x-team": "finance" },
          },
        }),
      ),
    );
    const { user, onSaved } = renderDialog({ editId: "a1" });
    await screen.findByLabelText("Name *");
    expect(
      screen.getByRole("combobox", { name: /Hate speech/ }),
    ).toHaveTextContent("BLOCK_LOW_AND_ABOVE");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(calls.update).toMatchObject([
      {
        adapter_metadata: {
          safety_settings: { hate_speech: "BLOCK_LOW_AND_ABOVE" },
          extra_headers: { "x-team": "finance" },
        },
      },
    ]);
  });

  it("gives a field a change reveals its default", async () => {
    adapterApi();
    mockApi(
      http.get(path("/adapter_schema/"), () =>
        HttpResponse.json({
          json_schema: {
            ...openaiSchema.json_schema,
            properties: {
              ...(openaiSchema.json_schema.properties as object),
              thinking: { type: "boolean", title: "Thinking", default: false },
            },
            if: { properties: { thinking: { const: true } } },
            // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
            then: {
              properties: {
                budget_tokens: {
                  type: "integer",
                  title: "Budget",
                  default: 1024,
                },
              },
            },
          },
        }),
      ),
    );
    const { user } = renderDialog({ providerId: OPENAI_ID });
    await user.click(await screen.findByRole("switch", { name: "Thinking" }));
    expect(await screen.findByLabelText("Budget")).toHaveValue(1024);
  });

  it("shows a save's error for a field the form is not showing above the form", async () => {
    adapterApi();
    mockApi(
      http.get(path("/adapter_schema/"), () =>
        HttpResponse.json({
          json_schema: {
            ...openaiSchema.json_schema,
            properties: {
              ...(openaiSchema.json_schema.properties as object),
              thinking: { type: "boolean", title: "Thinking", default: false },
            },
            if: { properties: { thinking: { const: true } } },
            // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
            then: {
              properties: {
                budget_tokens: { type: "integer", title: "Budget" },
              },
            },
          },
        }),
      ),
      http.post(path("/adapter/"), () =>
        HttpResponse.json(
          {
            type: "validation_error",
            errors: [
              {
                code: "invalid",
                detail: "Budget is too small.",
                attr: "budget_tokens",
              },
            ],
          },
          { status: 400 },
        ),
      ),
    );
    const { user, onSaved } = renderDialog({ providerId: OPENAI_ID });
    await user.type(await screen.findByLabelText("Name *"), "p");
    await user.type(screen.getByLabelText("API Key *"), "k");
    await user.click(screen.getByRole("button", { name: "Save LLM profile" }));
    expect(
      await screen.findByText(/Budget is too small\./),
    ).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("ignores a key that arrives for an abandoned sign-in", async () => {
    const calls = connectorApi();
    let keys = 0;
    let releaseFirst: (() => void) | undefined;
    mockApi(
      http.get("/api/v1/oauth/cache-key/google-oauth2", async () => {
        keys += 1;
        if (keys === 1) {
          await new Promise<void>((resolve) => {
            releaseFirst = resolve;
          });
          return HttpResponse.json({ cache_key: "oauth:stale" });
        }
        return HttpResponse.json({ cache_key: "oauth:fresh" });
      }),
    );
    const first = fakePopup();
    const { user } = renderDialog({ target: CONNECTOR, providerId: GDRIVE_ID });
    await user.click(
      await screen.findByRole("button", { name: "Sign in with Google" }),
    );
    await waitFor(() => expect(releaseFirst).toBeDefined());
    first.popup.closed = true;
    await screen.findByText(
      "The sign-in window closed before it finished.",
      {},
      { timeout: 2000 },
    );

    const second = fakePopup();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(second.popup.location.href).toContain("oauth%3Afresh"),
    );
    releaseFirst?.();
    await waitFor(() => expect(keys).toBe(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    signalOAuth("success");
    await screen.findByText("Signed in with Google");
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    await screen.findByText("Connected");
    expect(calls.test).toEqual([
      {
        connector_id: GDRIVE_ID,
        connector_metadata: { "oauth-key": "oauth:fresh" },
      },
    ]);
  });

  it("closes its sign-in window when the dialog goes, and a reopened one ignores that window", async () => {
    connectorApi();
    const { popup } = fakePopup();
    const first = renderDialog({ target: CONNECTOR, providerId: GDRIVE_ID });
    await first.user.click(
      await screen.findByRole("button", { name: "Sign in with Google" }),
    );
    await waitFor(() => expect(popup.location.href).toContain("oauth-key="));
    first.unmount();
    expect(popup.close).toHaveBeenCalled();

    renderDialog({ target: CONNECTOR, providerId: GDRIVE_ID });
    await screen.findByRole("button", { name: "Sign in with Google" });
    // The old window's outcome arrives with no sign-in under way.
    signalOAuth("success");
    expect(screen.queryByText("Signed in with Google")).not.toBeInTheDocument();
    expect(screen.queryByText("Sign-in failed")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Save connector" }),
    ).toBeDisabled();
  });

  it("frees the sign-in when its window closes without an outcome", async () => {
    connectorApi();
    const { popup } = fakePopup();
    const { user } = renderDialog({ target: CONNECTOR, providerId: GDRIVE_ID });
    await user.click(
      await screen.findByRole("button", { name: "Sign in with Google" }),
    );
    await waitFor(() => expect(popup.location.href).toContain("oauth-key="));
    popup.closed = true;
    expect(
      await screen.findByText(
        "The sign-in window closed before it finished.",
        {},
        { timeout: 2000 },
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
  });

  it("clears a test result when the user signs in again", async () => {
    connectorApi();
    fakePopup();
    const { user } = renderDialog({ target: CONNECTOR, editId: "c1" });
    await screen.findByLabelText("Name of the connector *");
    await user.click(screen.getByRole("button", { name: "Test connection" }));
    expect(await screen.findByText("Connected")).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "Sign in with Google" }),
    );
    expect(screen.queryByText("Connected")).not.toBeInTheDocument();
  });

  it("names the provider, not the profile, when the provider is not listed", async () => {
    adapterApi();
    mockApi(
      http.get(path("/supported_adapters/"), () => HttpResponse.json([])),
    );
    renderDialog({ editId: "a1" });
    expect(
      await screen.findByText("openai · credentials are encrypted at rest"),
    ).toBeInTheDocument();
  });

  it("holds test and save on an edit while a new sign-in is open", async () => {
    connectorApi();
    fakePopup();
    const { user } = renderDialog({ target: CONNECTOR, editId: "c1" });
    await screen.findByLabelText("Name of the connector *");
    expect(screen.getByRole("button", { name: "Save changes" })).toBeEnabled();
    await user.click(
      screen.getByRole("button", { name: "Sign in with Google" }),
    );
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Test connection" }),
    ).toBeDisabled();
    signalOAuth("success");
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Save changes" }),
      ).toBeEnabled(),
    );
  });
});

describe("ProfileFlowDialog: closing with unsaved settings", () => {
  // A confirm ignores answers in its first 400 ms; only Date is faked to pass it.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  const passGuard = () => act(() => vi.setSystemTime(Date.now() + 400));

  function renderWithConfirm() {
    const onOpenChange = vi.fn();
    const view = renderV1(
      <>
        <ProfileFlowDialog
          target={LLM}
          open
          onOpenChange={onOpenChange}
          providerId={OPENAI_ID}
        />
        <ConfirmHost />
      </>,
      { userEventOptions: { advanceTimers: () => undefined } },
    );
    return { ...view, onOpenChange };
  }

  it("closes an untouched form at once", async () => {
    adapterApi();
    const { user, onOpenChange } = renderWithConfirm();
    await screen.findByLabelText("Name *");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("asks before Escape drops typed settings, and Keep editing keeps them", async () => {
    adapterApi();
    const { user, onOpenChange } = renderWithConfirm();
    await user.type(await screen.findByLabelText("Name *"), "draft");
    await user.keyboard("{Escape}");
    const ask = await screen.findByRole("alertdialog", {
      name: "Discard your changes?",
    });
    passGuard();
    await user.click(within(ask).getByRole("button", { name: "Keep editing" }));
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(screen.getByLabelText("Name *")).toHaveValue("draft");
  });

  it("closes after a save without asking", async () => {
    adapterApi();
    const { user, onOpenChange } = renderWithConfirm();
    await user.type(await screen.findByLabelText("Name *"), "n");
    await user.type(screen.getByLabelText("API Key *"), "k");
    await user.click(screen.getByRole("button", { name: "Save LLM profile" }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("closes once the user chooses Discard", async () => {
    adapterApi();
    const { user, onOpenChange } = renderWithConfirm();
    await user.type(await screen.findByLabelText("Name *"), "draft");
    await user.click(screen.getByRole("button", { name: "Close" }));
    const ask = await screen.findByRole("alertdialog", {
      name: "Discard your changes?",
    });
    passGuard();
    await user.click(within(ask).getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  });
});
