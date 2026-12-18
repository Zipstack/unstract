import { screen, within } from "@testing-library/react";
import { renderV1 } from "@v1/test";
import { type JSX, useState } from "react";
import { describe, expect, it, vi } from "vitest";
import type { FileQueueItem, FileStatus } from "./files";
import { MultiFileQueue } from "./MultiFileQueue";

const ITEMS: readonly FileQueueItem[] = [
  { id: "a", name: "invoice.pdf", size: 2048, status: "done" },
  {
    id: "b",
    name: "contract.pdf",
    size: 4096,
    status: "failed",
    error: "The server did not answer.",
  },
  {
    id: "c",
    name: "scan.pdf",
    size: 8192,
    status: "uploading",
    progress: 40,
  },
  {
    id: "d",
    name: "lease.pdf",
    size: 1024,
    status: "failed",
    error: "Timed out.",
  },
  {
    id: "e",
    name: "notes.txt",
    size: 10,
    status: "rejected",
    error: "Not a PDF.",
  },
];

const row = (name: string) => {
  const item = screen
    .getAllByRole("listitem")
    .find((li) => li.textContent?.includes(name));
  if (!item) {
    throw new Error(`no row for ${name}`);
  }
  return item;
};
const statusOf = (name: string) =>
  row(name).querySelector("[data-status]")?.getAttribute("data-status");

/**
 * What a consumer does on retry: only the retried file goes back to the
 * queue; every other row keeps its state.
 */
function Harness({ onRetry }: { onRetry: (id: string) => void }): JSX.Element {
  const [items, setItems] = useState(ITEMS);
  return (
    <MultiFileQueue
      aria-label="Uploads"
      items={items}
      onRetry={(id) => {
        onRetry(id);
        setItems((current) =>
          current.map((item) =>
            item.id === id
              ? { ...item, status: "queued", error: undefined }
              : item,
          ),
        );
      }}
    />
  );
}

describe("MultiFileQueue rows", () => {
  it("lists each file with its size and status in words", () => {
    renderV1(<MultiFileQueue aria-label="Uploads" items={ITEMS} />);
    const list = screen.getByRole("list", { name: "Uploads" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(5);
    expect(row("invoice.pdf")).toHaveTextContent("2 KB");
    expect(row("invoice.pdf")).toHaveTextContent("Uploaded");
    expect(row("contract.pdf")).toHaveTextContent("Failed");
    expect(row("contract.pdf")).toHaveTextContent("The server did not answer.");
    expect(row("notes.txt")).toHaveTextContent("Not accepted");
    expect(row("notes.txt")).toHaveTextContent("Not a PDF.");
  });

  it("shows upload progress as a named progress bar", () => {
    renderV1(<MultiFileQueue aria-label="Uploads" items={ITEMS} />);
    const bar = screen.getByRole("progressbar", { name: "Uploading scan.pdf" });
    expect(bar).toHaveAttribute("aria-valuenow", "40");
    expect(row("scan.pdf")).toHaveTextContent("40%");
  });

  it("offers Retry only on failed rows", () => {
    renderV1(
      <MultiFileQueue aria-label="Uploads" items={ITEMS} onRetry={vi.fn()} />,
    );
    const retries = screen.getAllByRole("button", { name: /^Retry / });
    expect(retries.map((button) => button.getAttribute("aria-label"))).toEqual([
      "Retry contract.pdf",
      "Retry lease.pdf",
    ]);
  });

  it("removes a file, and cancels one that is uploading, by its id", async () => {
    const onRemove = vi.fn();
    const { user } = renderV1(
      <MultiFileQueue aria-label="Uploads" items={ITEMS} onRemove={onRemove} />,
    );
    await user.click(screen.getByRole("button", { name: "Remove notes.txt" }));
    await user.click(screen.getByRole("button", { name: "Cancel scan.pdf" }));
    expect(onRemove.mock.calls).toEqual([["e"], ["c"]]);
  });

  it("places data-testid on the list and each row", () => {
    renderV1(
      <MultiFileQueue aria-label="Uploads" items={ITEMS} data-testid="queue" />,
    );
    expect(screen.getByTestId("queue")).toBe(screen.getByRole("list"));
    expect(screen.getByTestId("queue-item-c")).toBe(row("scan.pdf"));
  });
});

describe("MultiFileQueue retry", () => {
  it("retries the failed file alone; every other row keeps its status", async () => {
    const onRetry = vi.fn();
    const { user } = renderV1(<Harness onRetry={onRetry} />);
    await user.click(
      screen.getByRole("button", { name: "Retry contract.pdf" }),
    );
    expect(onRetry).toHaveBeenCalledOnce();
    expect(onRetry).toHaveBeenCalledWith("b");
    expect(statusOf("contract.pdf")).toBe("queued");
    expect(statusOf("invoice.pdf")).toBe("done");
    expect(statusOf("scan.pdf")).toBe("uploading");
    expect(statusOf("lease.pdf")).toBe("failed");
    expect(statusOf("notes.txt")).toBe("rejected");
    expect(
      screen.getByRole("progressbar", { name: "Uploading scan.pdf" }),
    ).toHaveAttribute("aria-valuenow", "40");
  });

  it("retries from the keyboard", async () => {
    const onRetry = vi.fn();
    const { user } = renderV1(
      <MultiFileQueue aria-label="Uploads" items={ITEMS} onRetry={onRetry} />,
    );
    screen.getByRole("button", { name: "Retry lease.pdf" }).focus();
    await user.keyboard("{Enter}");
    expect(onRetry).toHaveBeenCalledWith("d");
  });
});

type FocusHarnessProps = Readonly<{
  /** The status a retried row moves to. */
  retryTo?: FileStatus;
  /** The status a removed or cancelled row moves to; left out, it leaves. */
  removeTo?: FileStatus;
  /** False leaves out Remove and Cancel. */
  removable?: boolean;
}>;

/** A consumer that changes the row as told, to see where focus lands. */
function FocusHarness({
  retryTo = "queued",
  removeTo,
  removable = true,
}: FocusHarnessProps): JSX.Element {
  const [items, setItems] = useState(ITEMS);
  const move = (id: string, status: FileStatus) =>
    setItems((current) =>
      current.map((item) =>
        item.id === id
          ? { ...item, status, progress: undefined, error: undefined }
          : item,
      ),
    );
  const remove = (id: string) =>
    removeTo
      ? move(id, removeTo)
      : setItems((current) => current.filter((item) => item.id !== id));
  return (
    <MultiFileQueue
      aria-label="Uploads"
      items={items}
      onRetry={(id) => move(id, retryTo)}
      onRemove={removable ? remove : undefined}
    />
  );
}

const press = async (
  user: ReturnType<typeof renderV1>["user"],
  name: string,
) => {
  screen.getByRole("button", { name }).focus();
  await user.keyboard("{Enter}");
};

describe("MultiFileQueue focus", () => {
  it("moves to the row's Remove when Retry goes away", async () => {
    const { user } = renderV1(<FocusHarness />);
    await press(user, "Retry contract.pdf");
    expect(statusOf("contract.pdf")).toBe("queued");
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove contract.pdf" }),
    );
  });

  it("moves to Cancel when a retried row starts uploading", async () => {
    const { user } = renderV1(<FocusHarness retryTo="uploading" />);
    await press(user, "Retry contract.pdf");
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Cancel contract.pdf" }),
    );
  });

  it("moves to Retry when a cancelled upload is marked failed", async () => {
    const { user } = renderV1(<FocusHarness removeTo="failed" />);
    await press(user, "Cancel scan.pdf");
    expect(statusOf("scan.pdf")).toBe("failed");
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Retry scan.pdf" }),
    );
  });

  it("moves to the next row with a button when the row keeps none", async () => {
    const { user } = renderV1(<FocusHarness removable={false} />);
    await press(user, "Retry contract.pdf");
    // scan.pdf is uploading with no Cancel, so lease.pdf is next.
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Retry lease.pdf" }),
    );
  });

  it("moves to the next row's first button when a row is removed", async () => {
    const { user } = renderV1(<FocusHarness />);
    await press(user, "Remove invoice.pdf");
    expect(screen.queryByText("invoice.pdf")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Retry contract.pdf" }),
    );
  });

  it("moves to the list when the last row is removed", async () => {
    const { user } = renderV1(<FocusHarness />);
    await press(user, "Remove notes.txt");
    expect(screen.queryByText("notes.txt")).not.toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Uploads" });
    expect(document.activeElement).toBe(list);
    expect(list).toHaveAttribute("tabindex", "-1");
  });

  it("still moves focus when the consumer changes the row after another render", async () => {
    const queue = (items: readonly FileQueueItem[]) => (
      <MultiFileQueue
        aria-label="Uploads"
        items={items}
        onRetry={vi.fn()}
        onRemove={vi.fn()}
      />
    );
    const { user, rerender } = renderV1(queue(ITEMS));
    await press(user, "Retry lease.pdf");
    // Another row ticks before the upload call returns.
    const ticked = ITEMS.map((item) =>
      item.id === "c" ? { ...item, progress: 60 } : item,
    );
    rerender(queue(ticked));
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Retry lease.pdf" }),
    );
    rerender(
      queue(
        ticked.map((item) =>
          item.id === "d"
            ? { ...item, status: "queued", error: undefined }
            : item,
        ),
      ),
    );
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove lease.pdf" }),
    );
  });

  it("leaves focus alone while the used button stays", async () => {
    const onRetry = vi.fn();
    const { user } = renderV1(
      <MultiFileQueue aria-label="Uploads" items={ITEMS} onRetry={onRetry} />,
    );
    await press(user, "Retry lease.pdf");
    expect(onRetry).toHaveBeenCalledWith("d");
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Retry lease.pdf" }),
    );
  });
});

describe("MultiFileQueue announcements", () => {
  it("keeps a polite summary that follows status changes", async () => {
    const { user } = renderV1(<Harness onRetry={vi.fn()} />);
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent(
      "5 files: 1 uploaded, 1 uploading, 2 failed, 1 not accepted",
    );
    await user.click(
      screen.getByRole("button", { name: "Retry contract.pdf" }),
    );
    expect(status).toHaveTextContent(
      "5 files: 1 uploaded, 1 uploading, 1 queued, 1 failed, 1 not accepted",
    );
  });
});
