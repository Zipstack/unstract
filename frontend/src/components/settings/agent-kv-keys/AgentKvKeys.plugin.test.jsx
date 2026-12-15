import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

/**
 * The review-settings action, which only exists where review does.
 *
 * `manual_review_v2` is a cloud app. On an OSS deployment the plugin is not
 * installed, the dynamic import fails, and the button must not render — a
 * button that opens a dialog for a feature the deployment does not have is
 * worse than no button, because the failure arrives after the click.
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

const KEY = {
  id: "11111111-2222-3333-4444-555555555555",
  name: "invoices",
  key: "••••1234",
  is_active: true,
};

const { AgentKvKeys } = await import("./AgentKvKeys.jsx");

describe("AgentKvKeys review-settings action", () => {
  it("renders no settings button where the review plugin is absent", async () => {
    // Not mocked: the import of a module this repo does not contain fails,
    // which is exactly what happens on an OSS deployment.
    axiosPrivate.mockResolvedValue({ data: [KEY] });

    render(<AgentKvKeys />);

    await waitFor(() => expect(axiosPrivate).toHaveBeenCalled());
    expect(
      screen.queryByLabelText(/Human review settings/i),
    ).not.toBeInTheDocument();
  });

  it("offers the webhook settings without the review plugin", async () => {
    axiosPrivate.mockResolvedValue({ data: [KEY] });

    render(<AgentKvKeys />);

    expect(
      await screen.findByLabelText("Webhook settings for invoices"),
    ).toBeInTheDocument();
  });

  // The plugin-PRESENT case is not testable from this repository: the
  // module does not exist here, so `vi.mock` has no path to resolve and the
  // real dynamic import still throws. It is covered where the plugin lives,
  // in `plugins/agent-kv-hitl/AgentKvHitlSettings.test.jsx`.
});
