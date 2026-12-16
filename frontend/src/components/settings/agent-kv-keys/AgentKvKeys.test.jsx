import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

/**
 * Which keys this screen manages.
 *
 * `AgentKvKeys` is a thin wrapper over the shared `ApiKeyManager`, and every
 * request it makes is built from one prop: `resourcePath`. A copy of
 * `PlatformApiKeys` that forgot to change that prop renders an identical,
 * entirely plausible screen — titled "SuperExtract API Keys", reached from the
 * SuperExtract nav entry — while creating, rotating and DELETING platform API
 * keys. Nothing visible distinguishes the two, so the URL is the assertion.
 */
const axiosPrivate = vi.fn(() => Promise.resolve({ data: [] }));

vi.mock("../../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => axiosPrivate,
}));
vi.mock("../../../hooks/useCopyToClipboard", () => ({
  useCopyToClipboard: () => vi.fn(),
}));
vi.mock("../../../hooks/useExceptionHandler.jsx", () => ({
  useExceptionHandler: () => (_err, fallback) => ({ content: fallback }),
}));
vi.mock("../../../store/alert-store", () => ({
  useAlertStore: () => ({ setAlertDetails: vi.fn() }),
}));
vi.mock("../../../store/session-store", () => ({
  useSessionStore: () => ({
    sessionDetails: { orgId: "org_test", orgName: "acme", csrfToken: "t" },
  }),
}));
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => vi.fn() };
});

const { ConfirmHost } = await import(
  "../../widgets/confirm-modal/ConfirmHost.jsx"
);
const { AgentKvKeys } = await import("./AgentKvKeys.jsx");

describe("AgentKvKeys", () => {
  beforeEach(() => {
    axiosPrivate.mockClear();
  });

  it("reads keys from the agent-kv resource, not the platform one", async () => {
    render(<AgentKvKeys />);

    await waitFor(() => expect(axiosPrivate).toHaveBeenCalled());

    const urls = axiosPrivate.mock.calls.map(([args]) => args?.url);
    expect(urls).toContain("/api/v1/unstract/org_test/agent-kv/keys/");
    expect(urls.join(" ")).not.toContain("platform-api");
  });

  it("is titled for the API the key is used against", async () => {
    render(<AgentKvKeys />);

    expect(
      await screen.findByText("SuperExtract API Keys"),
    ).toBeInTheDocument();
  });

  it("downloads the row's own Postman collection", async () => {
    const list = [
      { id: "key-1", name: "invoices", key: "****-1111", is_active: true },
      { id: "key-2", name: "receipts", key: "****-2222", is_active: true },
    ];
    axiosPrivate.mockImplementation(({ responseType }) =>
      Promise.resolve(
        responseType === "blob"
          ? { data: new Blob(["{}"]), headers: {} }
          : { data: list },
      ),
    );
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    render(<AgentKvKeys />);

    fireEvent.click(
      await screen.findByLabelText("Download Postman collection for receipts"),
    );

    expect(axiosPrivate).toHaveBeenLastCalledWith({
      method: "GET",
      url: "/api/v1/unstract/org_test/agent-kv/keys/key-2/postman-collection/",
      responseType: "blob",
    });
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
  });

  it("does not offer the download for an inactive key", async () => {
    axiosPrivate.mockResolvedValue({
      data: [{ id: "k", name: "old", key: "****-1111", is_active: false }],
    });
    render(<AgentKvKeys />);

    expect(
      await screen.findByLabelText("Download Postman collection for old"),
    ).toBeDisabled();
  });

  it("manages each key's own notifications", async () => {
    const base = "/api/v1/unstract/org_test/agent-kv/keys/key-2/notifications/";
    const row = {
      id: "n-1",
      name: "hook",
      url: "https://example.com/hook",
      notification_type: "WEBHOOK",
      platform: "API",
      authorization_type: "BEARER",
      authorization_key_masked: "****-cret",
      is_active: false,
    };
    axiosPrivate.mockImplementation(({ url, method }) => {
      if (url === base) {
        return Promise.resolve({ data: [row] });
      }
      if (method === "PUT") {
        return Promise.resolve({ data: { ...row, is_active: true } });
      }
      return Promise.resolve({
        data: [
          { id: "key-1", name: "invoices", key: "****-1111", is_active: true },
          { id: "key-2", name: "receipts", key: "****-2222", is_active: true },
        ],
      });
    });
    render(<AgentKvKeys />);

    fireEvent.click(await screen.findByLabelText("Notifications for receipts"));
    expect(await screen.findByText("hook")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch"));

    await waitFor(() =>
      expect(axiosPrivate).toHaveBeenLastCalledWith(
        expect.objectContaining({
          method: "PUT",
          url: `${base}n-1/`,
          data: expect.objectContaining({ is_active: true }),
        }),
      ),
    );
    const urls = axiosPrivate.mock.calls.map(([args]) => args.url);
    expect(
      urls.filter((url) => url.includes("/org_test/notifications/")),
    ).toEqual([]);
  });

  it("creates and deletes a notification on the key it was opened for", async () => {
    const base = "/api/v1/unstract/org_test/agent-kv/keys/key-1/notifications/";
    axiosPrivate.mockImplementation(({ url, method }) => {
      if (method === "POST") {
        return Promise.resolve({ data: { id: "n-9", name: "made" } });
      }
      return Promise.resolve({
        data: url === base ? [] : [{ id: "key-1", name: "invoices" }],
      });
    });
    const { baseElement } = render(
      <>
        <AgentKvKeys />
        <ConfirmHost />
      </>,
    );

    fireEvent.click(await screen.findByLabelText("Notifications for invoices"));
    fireEvent.click(
      await screen.findByRole("button", { name: "Create Notification" }),
    );
    for (const [id, value] of [
      ["name", "made"],
      ["url", "https://example.com/hook"],
      ["authorization_key", "token"],
    ]) {
      fireEvent.change(baseElement.querySelector(`#${id}`), {
        target: { value },
      });
    }
    fireEvent.click(
      screen.getByRole("button", { name: "Create Notification" }),
    );
    const row = (await screen.findByText("made")).closest("tr");
    expect(axiosPrivate).toHaveBeenCalledWith(
      expect.objectContaining({ method: "POST", url: base }),
    );

    const buttons = within(row).getAllByRole("button");
    fireEvent.click(buttons[buttons.length - 1]);
    fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(axiosPrivate).toHaveBeenCalledWith(
        expect.objectContaining({ method: "DELETE", url: `${base}n-9/` }),
      ),
    );
  });

  it("does not show one key's notifications under another", async () => {
    const pending = {};
    axiosPrivate.mockImplementation(({ url }) => {
      const key = url.match(/keys\/(key-\d)\/notifications/)?.[1];
      if (key) {
        return new Promise((resolve, reject) => {
          pending[key] = { resolve, reject };
        });
      }
      return Promise.resolve({
        data: [
          { id: "key-1", name: "invoices" },
          { id: "key-2", name: "receipts" },
        ],
      });
    });
    render(<AgentKvKeys />);

    fireEvent.click(await screen.findByLabelText("Notifications for invoices"));
    await waitFor(() => expect(pending["key-1"]).toBeDefined());
    fireEvent.click(screen.getByRole("button", { name: /close/i }));
    await act(async () => {
      pending["key-1"].resolve({
        data: [{ id: "n-1", name: "invoices hook" }],
      });
    });
    fireEvent.click(screen.getByLabelText("Notifications for receipts"));
    await waitFor(() => expect(pending["key-2"]).toBeDefined());
    await act(async () => {
      pending["key-2"].reject(new Error("down"));
    });

    expect(screen.getByText("Setup Notifications")).toBeInTheDocument();
    expect(screen.queryByText("invoices hook")).not.toBeInTheDocument();
  });
});
