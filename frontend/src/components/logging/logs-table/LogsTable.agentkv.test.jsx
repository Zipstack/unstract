import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

/**
 * The SuperExtract tab's column set and empty state.
 *
 * The empty state is the reason this file exists. `logsStaticContent` has an
 * entry for each of the four execution tabs and none for AGENT_KV, and the
 * shared branch reads `logsStaticContent[activeTab].addBtn` — so a fifth tab
 * that fell through to it would throw on `.addBtn` of undefined and take the
 * whole tab down the first time a user opened it with no jobs in range. Which
 * is the common case: a date filter that matches nothing.
 */
vi.mock("../../../store/session-store", () => ({
  useSessionStore: () => ({ sessionDetails: { orgName: "acme" } }),
}));

const navigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => navigate };
});

const { AGENT_KV_TAB, LogsTable } = await import("./LogsTable.jsx");

const PAGINATION = { current: 1, pageSize: 10, total: 0 };

function renderTable(props = {}) {
  return render(
    <LogsTable
      tableData={[]}
      loading={false}
      pagination={PAGINATION}
      setPagination={vi.fn()}
      setOrdering={vi.fn()}
      activeTab={AGENT_KV_TAB}
      executionIdSearch=""
      setExecutionIdSearch={vi.fn()}
      {...props}
    />,
  );
}

describe("LogsTable on the SuperExtract tab", () => {
  it("renders an empty tab instead of throwing on the missing static entry", () => {
    renderTable();
    expect(
      screen.getByText("No SuperExtract jobs in the selected range"),
    ).toBeInTheDocument();
  });

  it("offers no Add button, because a job is submitted to the API", () => {
    renderTable();
    expect(screen.queryByTestId("empty-state-action-btn")).toBeNull();
  });

  it("shows job columns, not the per-file execution columns", () => {
    renderTable({
      tableData: [
        {
          key: "job-1",
          executedAt: "7 Dec 2026",
          executionId: "job-1",
          status: "COMPLETED",
          extractor: "kv",
          pagesTotal: 12,
          apiKeyName: "qa-key",
          executionTime: 8.4,
          isTerminal: true,
        },
      ],
    });

    expect(screen.getByText("Job ID")).toBeInTheDocument();
    expect(screen.getByText("Extractor")).toBeInTheDocument();
    expect(screen.getByText("Pages")).toBeInTheDocument();
    // A job is one document, so these would print 0/0 in every row.
    expect(screen.queryByText("Files Processed")).toBeNull();
    expect(screen.queryByText("Execution Name")).toBeNull();
  });

  it("names a job that ran both extractors", () => {
    renderTable({
      tableData: [
        {
          key: "job-3",
          executedAt: "7 Dec 2026",
          executionId: "job-3",
          status: "RUNNING",
          extractor: "multi",
          pagesTotal: 4,
          executionTime: null,
        },
      ],
    });
    expect(screen.getByText("kv + table")).toBeInTheDocument();
    expect(screen.queryByText("multi")).toBeNull();
  });

  it("renders a zero page count rather than hiding it behind a dash", () => {
    /** `?? "-"`, not `|| "-"`: zero pages is a fact, not a missing value. */
    renderTable({
      tableData: [
        {
          key: "job-2",
          executedAt: "7 Dec 2026",
          executionId: "job-2",
          status: "FAILED",
          extractor: "kv",
          pagesTotal: 0,
          executionTime: null,
        },
      ],
    });
    expect(screen.getByText("0")).toBeInTheDocument();
  });

  it("shows the stage only while the job is still in one", () => {
    /**
     * On a terminal row the stage is the LAST stage reached, which reads as
     * though the job stopped there.
     */
    const row = {
      key: "job-3",
      executedAt: "7 Dec 2026",
      executionId: "job-3",
      status: "RUNNING",
      stage: "extraction",
      extractor: "kv",
      executionTime: null,
      isTerminal: false,
    };
    const { unmount } = renderTable({ tableData: [row] });
    expect(screen.getByText("extraction")).toBeInTheDocument();
    unmount();

    renderTable({
      tableData: [{ ...row, status: "COMPLETED", isTerminal: true }],
    });
    expect(screen.queryByText("extraction")).toBeNull();
  });

  it("drills down to the SuperExtract route, not the active tab's name", () => {
    renderTable({
      tableData: [
        {
          key: "job-4",
          executedAt: "7 Dec 2026",
          executionId: "job-4",
          status: "COMPLETED",
          extractor: "kv",
          executionTime: 1,
          isTerminal: true,
        },
      ],
    });
    fireEvent.click(screen.getByText("job-4"));
    expect(navigate).toHaveBeenCalledWith("AGENT_KV/job-4");
  });
});
