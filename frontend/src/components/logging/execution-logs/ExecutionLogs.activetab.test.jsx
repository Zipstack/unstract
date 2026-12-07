import { act, render, screen, waitFor } from "@testing-library/react";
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
    // Derived from `params`, not fixed to the list path. Pinning it to
    // `/org_test/logs` while `params.id` was set described a state the
    // `logs/:type/:id` route cannot produce: `currentPath` came out false, the
    // component ran the LIST fetch a real drill-down never performs, and that
    // fetch threw on the stub response and was swallowed into the mocked alert
    // store -- in three of the four tests, all of them green.
    // `key: "default"` is what a cold load actually looks like.
    useLocation: () => ({
      pathname: params.id
        ? `/org_test/logs/${params.type}/${params.id}`
        : "/org_test/logs",
      state: null,
      key: "default",
    }),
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
// Module-level, so the request is assertable and the stub is a shape the list
// endpoint actually returns. A fresh `vi.fn()` per render made both impossible.
const get = vi.fn().mockResolvedValue({
  data: { count: 0, results: [] },
});
vi.mock("../../../hooks/useAxiosPrivate", () => ({
  useAxiosPrivate: () => ({ get }),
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

  it("falls back to ETL for a route with no type, and lists ETL executions", async () => {
    /**
     * The highlight alone passed against the pre-change `useState("ETL")` AND
     * against the plausible wrong fix `useState(type ?? "ETL")`, so it guarded
     * nothing. The request it drives is the part that distinguishes them.
     */
    params.id = undefined;
    params.type = undefined;
    render(<ExecutionLogs />);

    await waitFor(() => expect(selected().join(" ")).toContain("ETL"));
    await waitFor(() =>
      expect(
        get.mock.calls.some(
          ([, config]) => config?.params?.execution_entity === "ETL",
        ),
      ).toBe(true),
    );
  });

  it("falls back to ETL rather than highlighting nothing on a junk type", async () => {
    params.id = JOB_ID;
    params.type = "NOT_A_TAB";
    render(<ExecutionLogs />);

    await waitFor(() => expect(selected().join(" ")).toContain("ETL"));
  });

  it("follows a :type change that happens without a remount", async () => {
    /**
     * The initialiser runs once per mount, and `type` can change without one:
     * the two routes that render this screen are siblings at the same depth, so
     * React reconciles rather than remounts. Seeding alone therefore left the
     * strip highlighting whichever tab was picked last, which is how the back
     * arrow landed on the wrong list.
     */
    params.id = JOB_ID;
    params.type = "AGENT_KV";
    const { rerender } = render(<ExecutionLogs />);
    await waitFor(() =>
      expect(selected().join(" ")).toContain("Agentic Extraction"),
    );

    params.type = "API";
    await act(async () => {
      rerender(<ExecutionLogs />);
    });

    expect(selected().join(" ")).toContain("API");
    expect(selected().join(" ")).not.toContain("Agentic Extraction");
  });
});
