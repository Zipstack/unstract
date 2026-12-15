import { screen } from "@testing-library/react";
import { NoPermission as NoPermissionAtOldPath } from "@v1/components/patterns/NoPermission";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { renderV1 } from "@v1/test";
import { FileText } from "lucide-react";
import { describe, expect, it, vi } from "vitest";
import {
  EmptyState,
  ErrorPanel,
  ErrorState,
  LoadingCards,
  LoadingDetail,
  LoadingTable,
  NoPermission,
  NoResults,
} from ".";

const KEYS = ["click", "{Enter}", " "] as const;

/* Activates the named button by mouse, Enter or Space. */
async function activate(
  name: string,
  how: (typeof KEYS)[number],
  user: ReturnType<typeof renderV1>["user"],
) {
  const button = screen.getByRole("button", { name });
  if (how === "click") {
    await user.click(button);
  } else {
    button.focus();
    await user.keyboard(how);
  }
}

describe.each(KEYS)("actions fire on %s", (how) => {
  it("runs the empty state's primary and secondary actions", async () => {
    const create = vi.fn();
    const importIt = vi.fn();
    const { user } = renderV1(
      <EmptyState
        icon={FileText}
        title="No projects yet"
        description="Create one."
        action={{ label: "New Project", onSelect: create }}
        secondaryAction={{ label: "Import Project", onSelect: importIt }}
      />,
    );
    await activate("New Project", how, user);
    expect(create).toHaveBeenCalledTimes(1);
    expect(importIt).not.toHaveBeenCalled();
    await activate("Import Project", how, user);
    expect(importIt).toHaveBeenCalledTimes(1);
  });

  it("clears the search from no results", async () => {
    const clear = vi.fn();
    const { user } = renderV1(
      <NoResults title="No matches" description="Try again." onClear={clear} />,
    );
    await activate("Clear search", how, user);
    expect(clear).toHaveBeenCalledTimes(1);
  });

  it("retries from the inline error", async () => {
    const retry = vi.fn();
    const { user } = renderV1(
      <ErrorState title="Couldn't load runs" onRetry={retry} />,
    );
    await activate("Retry", how, user);
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it("retries from the error panel", async () => {
    const retry = vi.fn();
    const { user } = renderV1(
      <ErrorPanel
        title="Couldn't load"
        description="Try again."
        onRetry={retry}
      />,
    );
    await activate("Retry", how, user);
    expect(retry).toHaveBeenCalledTimes(1);
  });
});

it("names the empty state by its heading and carries its test id", () => {
  renderV1(
    <EmptyState icon={FileText} title="No projects yet" description="Body" />,
  );
  const region = screen.getByRole("region", { name: "No projects yet" });
  expect(region).toHaveAttribute("data-testid", STATE_TEST_IDS.empty);
  expect(
    screen.getByRole("heading", { level: 2, name: "No projects yet" }),
  ).toBeInTheDocument();
  expect(screen.queryByRole("button")).toBeNull();
  expect(region.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
});

it("gives no results its own test id", () => {
  renderV1(<NoResults title="None" description="Body" onClear={vi.fn()} />);
  expect(screen.getByTestId(STATE_TEST_IDS.noResults)).toBeInTheDocument();
});

it("announces both error forms as alerts with the error test id", () => {
  renderV1(
    <>
      <ErrorState title="Inline" requestId="req-7" onRetry={vi.fn()} />
      <ErrorPanel title="Panel" description="Body" onRetry={vi.fn()} />
    </>,
  );
  const alerts = screen.getAllByRole("alert");
  expect(alerts).toHaveLength(2);
  for (const alert of alerts) {
    expect(alert).toHaveAttribute("data-testid", STATE_TEST_IDS.error);
  }
  expect(alerts[0]).toHaveTextContent("Request ID req-7");
});

it("shows no permission as the page's h1 with no actions", () => {
  renderV1(<NoPermission />);
  expect(
    screen.getByRole("heading", {
      level: 1,
      name: "You don't have access to this page",
    }),
  ).toBeInTheDocument();
  expect(screen.getByTestId(STATE_TEST_IDS.noPermission)).toBeInTheDocument();
  expect(screen.queryByRole("button")).toBeNull();
});

it("takes no permission's copy from props", () => {
  renderV1(<NoPermission title="Admins only" description="Ask an admin." />);
  expect(
    screen.getByRole("heading", { level: 1, name: "Admins only" }),
  ).toBeInTheDocument();
  expect(screen.getByText("Ask an admin.")).toBeInTheDocument();
});

it.each([
  ["table", <LoadingTable key="t" label="Loading rows" />],
  ["cards", <LoadingCards key="c" label="Loading rows" />],
  ["detail", <LoadingDetail key="d" label="Loading rows" />],
])("loading %s carries the loading test id and one named status", (_name, element) => {
  renderV1(element);
  expect(screen.getByTestId(STATE_TEST_IDS.loading)).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("Loading rows");
  expect(document.querySelector(".lucide")).toBeNull();
});

it("still exports NoPermission from its old path", () => {
  expect(NoPermissionAtOldPath).toBe(NoPermission);
});
