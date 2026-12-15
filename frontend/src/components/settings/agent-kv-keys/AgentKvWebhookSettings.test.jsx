import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const axiosPrivate = vi.fn();
const setAlertDetails = vi.fn();

vi.mock("../../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => axiosPrivate,
}));
vi.mock("../../../store/alert-store", () => ({
  useAlertStore: () => ({ setAlertDetails }),
}));
vi.mock("../../../store/session-store", () => ({
  useSessionStore: () => ({
    sessionDetails: { orgId: "org_test", csrfToken: "t" },
  }),
}));
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => vi.fn() };
});

const { AgentKvWebhookSettings } = await import("./AgentKvWebhookSettings.jsx");

const ENDPOINT =
  "/api/v1/unstract/org_test/agent-kv/keys/key-1/webhook-config/";
const EMPTY = {
  url: "",
  authorization_type: "BEARER",
  authorization_header: "",
  authorization_key_set: false,
};
const SAVED = {
  ...EMPTY,
  url: "https://hook.example/x",
  authorization_key_set: true,
};

const open = async (config) => {
  axiosPrivate.mockImplementation(({ method }) =>
    Promise.resolve({ data: method === "GET" ? config : {} }),
  );
  const onClose = vi.fn();
  render(
    <AgentKvWebhookSettings
      agentKvKey={{ id: "key-1", name: "invoices" }}
      onClose={onClose}
    />,
  );
  await screen.findByLabelText("Webhook URL");
  return onClose;
};
const type = (label, value) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const save = () => screen.getByRole("button", { name: "Save" });
const sent = () =>
  axiosPrivate.mock.calls.map(([args]) => args).find((a) => a.method !== "GET");

describe("AgentKvWebhookSettings", () => {
  beforeEach(() => {
    axiosPrivate.mockReset();
    setAlertDetails.mockReset();
  });

  it("saves a URL and bearer token for the row's own key", async () => {
    const onClose = await open(EMPTY);
    type("Webhook URL", "https://hook.example/x");
    expect(save()).toBeDisabled();
    type("Bearer token", "s3cret");

    fireEvent.click(save());

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(sent()).toMatchObject({
      method: "PUT",
      url: ENDPOINT,
      data: {
        url: "https://hook.example/x",
        authorization_type: "BEARER",
        authorization_key: "s3cret",
      },
    });
  });

  it("masks the token field and says one is saved", async () => {
    await open(SAVED);

    const field = screen.getByLabelText("Bearer token");
    expect(field).toHaveAttribute("type", "password");
    expect(field).toHaveValue("");
    expect(screen.getByText(/One is saved/)).toBeInTheDocument();
  });

  it("leaves the token out of the request to keep the saved one", async () => {
    await open(SAVED);

    fireEvent.click(save());

    await waitFor(() => expect(sent()).toBeDefined());
    expect(sent().data).not.toHaveProperty("authorization_key");
  });

  it("asks for the token again once the URL changes", async () => {
    await open(SAVED);
    expect(save()).toBeEnabled();

    type("Webhook URL", "https://other.example/x");

    expect(save()).toBeDisabled();
    expect(screen.getByText(/Enter it again/)).toBeInTheDocument();
    type("Bearer token", "new");
    expect(save()).toBeEnabled();
  });

  it("shows a refusal beside the field and stays open", async () => {
    const onClose = await open(SAVED);
    axiosPrivate.mockRejectedValue({
      response: {
        data: {
          type: "validation_error",
          errors: [{ attr: "url", detail: "must be an https URL" }],
        },
      },
    });

    fireEvent.click(save());

    expect(await screen.findByText("must be an https URL")).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(setAlertDetails).not.toHaveBeenCalled();
  });

  it("cannot save over settings it failed to read", async () => {
    axiosPrivate.mockRejectedValue(new Error("down"));
    render(
      <AgentKvWebhookSettings
        agentKvKey={{ id: "key-1", name: "invoices" }}
        onClose={vi.fn()}
      />,
    );

    expect(
      await screen.findByText("These settings could not be read"),
    ).toBeInTheDocument();
    expect(save()).toBeDisabled();
  });

  it("offers Remove only when a webhook is saved", async () => {
    await open(EMPTY);

    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
  });
});
