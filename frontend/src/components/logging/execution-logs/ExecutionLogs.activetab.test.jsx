import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

/**
 * Which tab the Logs screen highlights when a drill-down is opened COLD -- a
 * shared link, or a reload of `/logs/<type>/<job_id>`.
 *
 * Arriving from a list, the tab state is already set and survives the
 * navigation, so this only ever broke on a cold load: `activeTab` started at
 * the literal "ETL" regardless of the route, so every tab's log page claimed
 * to be an ETL execution and the back arrow returned to the ETL list.
 */
const params = { id: undefined, type: undefined };

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return {
    ...actual,
    useParams: () => params,
    useNavigate: () => vi.fn(),
    useLocation: () => ({ pathname: "/org_test/logs", state: null, key: "k" }),
  };
});

// The nav bar is what renders the tab strip; the drill-downs and the table are
// not under test here.
vi.mock("../../navigations/tool-nav-bar/ToolNavBar", () => ({
  ToolNavBar: ({ customButtons }) => <div>{customButtons}</div>,
}));
vi.mock("../agent-kv-job-logs/AgentKvJobLogs", () => ({
  AgentKvJobLogs: () => <div data-testid="agent-kv-logs" />,
}));
vi.mock("../detailed-logs/DetailedLogs", () => ({
  DetailedLogs: () => <div data-testid="detailed-logs" />,
}));
vi.mock("../../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => ({ get: vi.fn().mockResolvedValue({ data: {} }) }),
}));
vi.mock("../../../hooks/useExceptionHandler", () => ({
  useExceptionHandler: () => (_err, fallback) => ({ content: fallback }),
}));
vi.mock("../../../hooks/useRequestUrl", () => ({
  default: () => ({ getUrl: (path) => `/api/v1/unstract/org_test${path}` }),
}));
vi.mock("../../../store/alert-store", () => ({
  useAlertStore: () => ({ setAlertDetails: vi.fn() }),
}));
vi.mock("../../../store/session-store", () => ({
  useSessionStore: () => ({ sessionDetails: { orgName: "org_test" } }),
}));

const { ExecutionLogs } = await import("./ExecutionLogs.jsx");

const JOB_ID = "11111111-2222-3333-4444-555555555555";

function selected() {
  return screen
    .getAllByRole("tab")
    .filter((tab) => tab.getAttribute("aria-selected") === "true")
    .map((tab) => tab.textContent);
}

describe("ExecutionLogs active tab on a cold drill-down load", () => {
  it("highlights Agentic Extraction for an AGENT_KV job log", async () => {
    params.id = JOB_ID;
    params.type = "AGENT_KV";
    render(<ExecutionLogs />);

    await waitFor(() =>
      expect(selected().join(" ")).toContain("Agentic Extraction"),
    );
    expect(screen.getByTestId("agent-kv-logs")).toBeInTheDocument();
  });

  it("highlights the tab the route names for the other drill-downs too", async () => {
    /** The same cold-load fault applied to every tab, not just the new one. */
    params.id = JOB_ID;
    params.type = "API";
    render(<ExecutionLogs />);

    await waitFor(() => expect(selected().join(" ")).toContain("API"));
    expect(selected().join(" ")).not.toContain("ETL");
  });

  it("falls back to ETL for a route with no type", async () => {
    params.id = undefined;
    params.type = undefined;
    render(<ExecutionLogs />);

    await waitFor(() => expect(selected().join(" ")).toContain("ETL"));
  });

  it("falls back to ETL rather than highlighting nothing on a junk type", async () => {
    params.id = JOB_ID;
    params.type = "NOT_A_TAB";
    render(<ExecutionLogs />);

    await waitFor(() => expect(selected().join(" ")).toContain("ETL"));
  });
});
