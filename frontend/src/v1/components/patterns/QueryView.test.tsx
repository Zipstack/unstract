import { useQuery } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { adapterQueries } from "@v1/services/adapters";
import { onSessionExpired, setOrganizationId } from "@v1/services/context";
import {
  apiPath,
  createTestQueryClient,
  DEFAULT_SESSION,
  delay,
  HttpResponse,
  http as mock,
  mockApi,
  renderV1,
} from "@v1/test";
import { adapterFixtures, adapterHandlers } from "@v1/test/fixtures/adapters";
import { Component, type JSX, type ReactNode, useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QueryView } from "./QueryView";

const ADAPTERS = apiPath(DEFAULT_SESSION, "/adapter/");

function Names(): JSX.Element {
  const query = useQuery(adapterQueries.list({ adapterType: "LLM" }));
  return (
    <QueryView query={query}>
      {(rows) => <p>{rows.map((row) => row.adapter_name).join(", ")}</p>}
    </QueryView>
  );
}

beforeEach(() => setOrganizationId(DEFAULT_SESSION.organization.id));
afterEach(() => setOrganizationId(null));

it("shows a skeleton while loading, then the data", async () => {
  mockApi(
    mock.get(ADAPTERS, async () => {
      await delay(20);
      return HttpResponse.json(adapterFixtures.llm);
    }),
  );
  const { container } = renderV1(<Names />);
  expect(container.querySelector("[data-slot='skeleton-text']")).not.toBeNull();
  expect(screen.getByTestId(STATE_TEST_IDS.loading)).toBeInTheDocument();
  expect(await screen.findByText("OpenAI GPT-4o, Claude")).toBeInTheDocument();
});

it("shows the error with its request id, and Retry fetches again", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  mockApi(
    mock.get(
      ADAPTERS,
      () =>
        HttpResponse.json(
          { error: "Database down" },
          { status: 500, headers: { "X-Request-ID": "req-42" } },
        ),
      { once: true },
    ),
    ...adapterHandlers(DEFAULT_SESSION),
  );
  const { user, container } = renderV1(<Names />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Database down");
  expect(alert).toHaveTextContent("Request ID req-42");
  await expect(container).toHaveNoA11yViolations();
  await user.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("OpenAI GPT-4o, Claude")).toBeInTheDocument();
});

it("swaps the alert for the skeleton as soon as Retry is clicked", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  let requests = 0;
  mockApi(
    mock.get(ADAPTERS, async () => {
      requests += 1;
      if (requests === 1) {
        return HttpResponse.json({ error: "Database down" }, { status: 500 });
      }
      await delay(50);
      return HttpResponse.json(adapterFixtures.llm);
    }),
  );
  const { user, container } = renderV1(<Names />);
  await user.click(await screen.findByRole("button", { name: "Retry" }));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(container.querySelector("[data-slot='skeleton-text']")).not.toBeNull();
  expect(await screen.findByText("OpenAI GPT-4o, Claude")).toBeInTheDocument();
  expect(requests).toBe(2);
});

it("keeps the skeleton, with no alert or Retry, when the first fetch finds the session expired", async () => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  const expired = vi.fn();
  const cleanup = onSessionExpired(expired);
  mockApi(
    mock.get(ADAPTERS, () =>
      HttpResponse.json({ message: "Unauthorized" }, { status: 401 }),
    ),
  );
  const { container } = renderV1(<Names />);
  await waitFor(() => expect(expired).toHaveBeenCalledTimes(1));
  await waitFor(() =>
    expect(
      container.querySelector("[data-slot='skeleton-text']"),
    ).not.toBeNull(),
  );
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  cleanup();
});

it("shows NoPermission, announced and with no Retry, when the first fetch is forbidden", async () => {
  mockApi(
    mock.get(ADAPTERS, () =>
      HttpResponse.json(
        { detail: "You do not have permission to perform this action." },
        { status: 403, headers: { "X-Request-ID": "req-43" } },
      ),
    ),
  );
  renderV1(<Names />);
  expect(
    await screen.findByTestId(STATE_TEST_IDS.noPermission),
  ).toBeInTheDocument();
  // Inside a page, under the context bar's h1.
  expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(
    "You don't have access to this",
  );
  // DRF's generic refusal names no cause, so the default next step stays.
  const panel = screen.getByTestId(STATE_TEST_IDS.noPermission);
  expect(panel).toHaveTextContent(
    "Ask an admin of this organisation if you need it.",
  );
  expect(panel).toHaveTextContent("Request ID req-43");
  // Announced, but as the panel rather than an error alert.
  expect(screen.getByRole("alert")).toBe(panel);
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
});

it("keeps the default next step when a forbidden first fetch has no body", async () => {
  mockApi(mock.get(ADAPTERS, () => new HttpResponse(null, { status: 403 })));
  renderV1(<Names />);
  expect(
    await screen.findByTestId(STATE_TEST_IDS.noPermission),
  ).toHaveTextContent("Ask an admin of this organisation if you need it.");
});

it("shows the backend's reason when a forbidden first fetch gives one", async () => {
  const reason = "Members can only use keys for deployments they own.";
  mockApi(
    mock.get(ADAPTERS, () =>
      HttpResponse.json({ detail: reason }, { status: 403 }),
    ),
  );
  renderV1(<Names />);
  const panel = await screen.findByTestId(STATE_TEST_IDS.noPermission);
  expect(panel).toHaveTextContent(reason);
  expect(panel).not.toHaveTextContent("Ask an admin");
});

it("offers a reload, not NoPermission, when the tab's organisation is no longer the session's", async () => {
  mockApi(
    mock.get(ADAPTERS, () =>
      HttpResponse.json(
        { message: "Organization access denied" },
        { status: 403 },
      ),
    ),
  );
  renderV1(<Names />);
  const button = await screen.findByRole("button", { name: "Reload" });
  // Stubbed only now: the request builds its URL from the real location.
  const reload = vi.fn();
  vi.stubGlobal("location", { ...window.location, reload });
  await userEvent.click(button);
  expect(reload).toHaveBeenCalledOnce();
  expect(screen.getByRole("alert")).toHaveTextContent(
    "Your organisation was changed in another tab.",
  );
  expect(screen.queryByTestId(STATE_TEST_IDS.noPermission)).toBeNull();
});

it("takes a custom loading view", () => {
  mockApi(
    mock.get(ADAPTERS, async () => {
      await delay(20);
      return HttpResponse.json([]);
    }),
  );
  function Custom(): JSX.Element {
    const query = useQuery(adapterQueries.list({ adapterType: "LLM" }));
    return (
      <QueryView query={query} loading={<p>Loading adapters</p>}>
        {() => null}
      </QueryView>
    );
  }
  renderV1(<Custom />);
  expect(screen.getByText("Loading adapters")).toBeInTheDocument();
});

it("keeps the data on screen, with no alert, when a refresh fails", async () => {
  const toast = vi.spyOn(console, "error").mockImplementation(() => undefined);
  mockApi(...adapterHandlers(DEFAULT_SESSION));
  function Refreshable(): JSX.Element {
    const query = useQuery(adapterQueries.list({ adapterType: "LLM" }));
    return (
      <>
        <p>Status {query.status}</p>
        <button type="button" onClick={() => void query.refetch()}>
          Refresh
        </button>
        <QueryView query={query}>
          {(rows) => <p>{rows.map((row) => row.adapter_name).join(", ")}</p>}
        </QueryView>
      </>
    );
  }
  const { user } = renderV1(<Refreshable />);
  expect(await screen.findByText("OpenAI GPT-4o, Claude")).toBeInTheDocument();
  mockApi(mock.get(ADAPTERS, () => HttpResponse.json({}, { status: 500 })));
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() =>
    expect(screen.getByText("Status error")).toBeInTheDocument(),
  );
  expect(screen.getByText("OpenAI GPT-4o, Claude")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
  // No notifier is mounted, so the toast falls back to the console.
  expect(toast).toHaveBeenCalledTimes(1);
});

it("renders a successful query whose select gives undefined, not an alert", async () => {
  mockApi(...adapterHandlers(DEFAULT_SESSION));
  function Pick(): JSX.Element {
    const query = useQuery({
      ...adapterQueries.list({ adapterType: "LLM" }),
      select: (rows) => rows.find((row) => row.adapter_name === "Mistral"),
    });
    return (
      <QueryView query={query}>
        {(row) => <p>{row?.adapter_name ?? "No match"}</p>}
      </QueryView>
    );
  }
  renderV1(<Pick />);
  expect(await screen.findByText("No match")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("reports a failed refresh once, as a toast, when select gave undefined", async () => {
  const toast = vi.spyOn(console, "error").mockImplementation(() => undefined);
  mockApi(...adapterHandlers(DEFAULT_SESSION));
  function Pick(): JSX.Element {
    const query = useQuery({
      ...adapterQueries.list({ adapterType: "LLM" }),
      select: (rows) => rows.find((row) => row.adapter_name === "Mistral"),
    });
    return (
      <>
        <p>Status {query.status}</p>
        <button type="button" onClick={() => void query.refetch()}>
          Refresh
        </button>
        <QueryView query={query}>
          {(row) => <p>{row?.adapter_name ?? "No match"}</p>}
        </QueryView>
      </>
    );
  }
  const { user } = renderV1(<Pick />);
  expect(await screen.findByText("No match")).toBeInTheDocument();
  mockApi(mock.get(ADAPTERS, () => HttpResponse.json({}, { status: 500 })));
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() =>
    expect(screen.getByText("Status error")).toBeInTheDocument(),
  );
  expect(screen.getByText("No match")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(toast).toHaveBeenCalledTimes(1);
});

class Boundary extends Component<{ children: ReactNode }, { error?: Error }> {
  override state: { error?: Error } = {};

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  override render(): ReactNode {
    return this.state.error ? (
      <p>Caught {this.state.error.message}</p>
    ) : (
      this.props.children
    );
  }
}

it("leaves a select that throws to the error boundary", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  mockApi(...adapterHandlers(DEFAULT_SESSION));
  function Broken(): JSX.Element {
    const query = useQuery({
      ...adapterQueries.list({ adapterType: "LLM" }),
      select: (): never => {
        throw new TypeError("bad select");
      },
    });
    return <QueryView query={query}>{() => <p>Rows</p>}</QueryView>;
  }
  renderV1(
    <Boundary>
      <Broken />
    </Boundary>,
  );
  expect(await screen.findByText("Caught bad select")).toBeInTheDocument();
});

it("shows the loading view, not undefined data, while a select that throws waits on a fetch", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  mockApi(
    mock.get(ADAPTERS, async () => {
      await delay(50);
      return HttpResponse.json(adapterFixtures.llm);
    }),
  );
  const queryClient = createTestQueryClient();
  queryClient.setQueryData(
    adapterQueries.list({ adapterType: "LLM" }).queryKey,
    adapterFixtures.llm,
  );
  const given: unknown[] = [];
  function Broken(): JSX.Element {
    const query = useQuery({
      ...adapterQueries.list({ adapterType: "LLM" }),
      select: (): never => {
        throw new TypeError("bad select");
      },
    });
    return (
      <QueryView query={query} loading={<p>Loading</p>}>
        {(rows) => {
          given.push(rows);
          return <p>Rows</p>;
        }}
      </QueryView>
    );
  }
  renderV1(
    <Boundary>
      <Broken />
    </Boundary>,
    { queryClient },
  );
  expect(screen.getByText("Loading")).toBeInTheDocument();
  expect(await screen.findByText("Caught bad select")).toBeInTheDocument();
  expect(given).toEqual([]);
});

it("leaves a select that throws after a failed refresh to the error boundary", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  mockApi(...adapterHandlers(DEFAULT_SESSION));
  function Breakable(): JSX.Element {
    const [broken, setBroken] = useState(false);
    const query = useQuery({
      ...adapterQueries.list({ adapterType: "LLM" }),
      select: (rows) => {
        if (broken) {
          throw new TypeError("bad select");
        }
        return rows;
      },
    });
    return (
      <>
        <p>Status {query.status}</p>
        <button type="button" onClick={() => void query.refetch()}>
          Refresh
        </button>
        <button type="button" onClick={() => setBroken(true)}>
          Break
        </button>
        <QueryView query={query}>
          {(rows) => <p>{rows.map((row) => row.adapter_name).join(", ")}</p>}
        </QueryView>
      </>
    );
  }
  const { user } = renderV1(
    <Boundary>
      <Breakable />
    </Boundary>,
  );
  expect(await screen.findByText("OpenAI GPT-4o, Claude")).toBeInTheDocument();
  mockApi(mock.get(ADAPTERS, () => HttpResponse.json({}, { status: 500 })));
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() =>
    expect(screen.getByText("Status error")).toBeInTheDocument(),
  );
  await user.click(screen.getByRole("button", { name: "Break" }));
  expect(await screen.findByText("Caught bad select")).toBeInTheDocument();
});
