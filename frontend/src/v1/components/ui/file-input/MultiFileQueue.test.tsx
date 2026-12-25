import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { ConfirmHost, confirm } from "@v1/components/ui/dialog";
import { ANSWER_GUARD_MS } from "@v1/components/ui/dialog/ConfirmHost";
import { renderV1 } from "@v1/test";
import { type JSX, useRef, useState } from "react";
import { describe, expect, it, onTestFinished, vi } from "vitest";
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
  /** The starting rows; default `ITEMS`. */
  start?: readonly FileQueueItem[];
}>;

function FocusHarness({
  retryTo = "queued",
  removeTo,
  removable = true,
  start = ITEMS,
}: FocusHarnessProps): JSX.Element {
  const [items, setItems] = useState(start);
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

const queue = (items: readonly FileQueueItem[]) => (
  <MultiFileQueue
    aria-label="Uploads"
    items={items}
    onRetry={vi.fn()}
    onRemove={vi.fn()}
  />
);

const TICKED = ITEMS.map((item) =>
  item.id === "c" ? { ...item, progress: 60 } : item,
);

/** `items` with row `id` sent back to the queue, as a consumer does on Retry. */
const retried = (items: readonly FileQueueItem[], id: string) =>
  items.map((item) =>
    item.id === id
      ? { ...item, status: "queued" as const, error: undefined }
      : item,
  );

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

  it("moves to the previous row's first button when the last row is removed", async () => {
    const { user } = renderV1(<FocusHarness />);
    await press(user, "Remove notes.txt");
    expect(screen.queryByText("notes.txt")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Retry lease.pdf" }),
    );
  });

  it("moves to the list when the only row is removed", async () => {
    const { user } = renderV1(<FocusHarness start={ITEMS.slice(4)} />);
    await press(user, "Remove notes.txt");
    expect(screen.queryByText("notes.txt")).not.toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Uploads" });
    expect(document.activeElement).toBe(list);
    expect(list).toHaveAttribute("tabindex", "-1");
  });

  it("still moves focus when the consumer changes the row after another render", async () => {
    const { user, rerender } = renderV1(queue(ITEMS));
    await press(user, "Retry lease.pdf");
    // Another row ticks before the upload call returns.
    rerender(queue(TICKED));
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Retry lease.pdf" }),
    );
    rerender(queue(retried(TICKED, "d")));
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

  it("leaves focus on the page when the user moved it there and the button stays", async () => {
    const { user, rerender } = renderV1(queue(ITEMS));
    await press(user, "Retry lease.pdf");
    (document.activeElement as HTMLElement).blur();
    expect(document.activeElement).toBe(document.body);
    rerender(queue(TICKED));
    expect(document.activeElement).toBe(document.body);
  });

  it("forgets the button once the user clicks outside the list", async () => {
    const { user, rerender } = renderV1(
      <>
        <p>Elsewhere</p>
        {queue(ITEMS)}
      </>,
    );
    await press(user, "Retry lease.pdf");
    await user.click(screen.getByText("Elsewhere"));
    expect(document.activeElement).toBe(document.body);
    rerender(
      <>
        <p>Elsewhere</p>
        {queue(retried(TICKED, "d"))}
      </>,
    );
    expect(document.activeElement).toBe(document.body);
  });

  it("moves focus after a click that did not focus the button", () => {
    const { rerender } = renderV1(queue(ITEMS));
    fireEvent.click(screen.getByRole("button", { name: "Retry lease.pdf" }));
    expect(document.activeElement).toBe(document.body);
    rerender(queue(TICKED));
    expect(document.activeElement).toBe(document.body);
    rerender(queue(retried(TICKED, "d")));
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove lease.pdf" }),
    );
  });

  it("follows a retried row through queued, uploading and done", async () => {
    const { user, rerender } = renderV1(queue(ITEMS));
    const at = (status: FileStatus) =>
      ITEMS.map((item) =>
        item.id === "b" ? { ...item, status, error: undefined } : item,
      );
    await press(user, "Retry contract.pdf");
    for (const [status, button] of [
      ["queued", "Remove contract.pdf"],
      ["uploading", "Cancel contract.pdf"],
      ["done", "Remove contract.pdf"],
    ] as const) {
      rerender(queue(at(status)));
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: button }),
      );
    }
  });

  it("keeps focus in the row when an upload ends while Cancel has focus", () => {
    const { rerender } = renderV1(queue(ITEMS));
    screen.getByRole("button", { name: "Cancel scan.pdf" }).focus();
    rerender(
      queue(
        ITEMS.map((item) =>
          item.id === "c" ? { ...item, status: "done" as const } : item,
        ),
      ),
    );
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove scan.pdf" }),
    );
  });

  it("does not take focus back once it moved to a control outside the list", () => {
    const page = (items: readonly FileQueueItem[], start: boolean) => (
      <>
        {queue(items)}
        {start ? <button type="button">Start</button> : null}
      </>
    );
    const { rerender } = renderV1(page(ITEMS, true));
    screen.getByRole("button", { name: "Cancel scan.pdf" }).focus();
    screen.getByRole("button", { name: "Start" }).focus();
    // Start goes away with focus on it, then the row changes.
    rerender(page(ITEMS, false));
    rerender(
      page(
        ITEMS.map((item) =>
          item.id === "c" ? { ...item, status: "done" as const } : item,
        ),
        false,
      ),
    );
    expect(document.activeElement).toBe(document.body);
  });

  it("removes one file per press of Enter, however long it is held", () => {
    renderV1(<FocusHarness />);
    const remove = screen.getByRole("button", { name: "Remove invoice.pdf" });
    // The browser clicks a button on each keydown that is not prevented.
    expect(fireEvent.keyDown(remove, { key: "Enter" })).toBe(true);
    expect(fireEvent.keyDown(remove, { key: "Enter", repeat: true })).toBe(
      false,
    );
    expect(fireEvent.keyDown(remove, { key: "Tab", repeat: true })).toBe(true);
  });

  it("leaves focus where the consumer moved it", async () => {
    function Moving(): JSX.Element {
      const [items, setItems] = useState(ITEMS);
      const field = useRef<HTMLInputElement | null>(null);
      return (
        <>
          <input aria-label="Batch name" ref={field} />
          <MultiFileQueue
            aria-label="Uploads"
            items={items}
            onRemove={(id) => {
              field.current?.focus();
              setItems((current) => current.filter((item) => item.id !== id));
            }}
          />
        </>
      );
    }
    const { user } = renderV1(<Moving />);
    await press(user, "Remove invoice.pdf");
    expect(screen.queryByText("invoice.pdf")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(
      screen.getByRole("textbox", { name: "Batch name" }),
    );
  });

  it("lands in the queue after a Remove that asks first, with renders while it asks", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    onTestFinished(() => {
      vi.useRealTimers();
    });
    function Asking({ progress }: { progress: number }): JSX.Element {
      const [items, setItems] = useState(ITEMS);
      return (
        <>
          <MultiFileQueue
            aria-label="Uploads"
            items={items.map((item) =>
              item.id === "c" ? { ...item, progress } : item,
            )}
            onRemove={async (id) => {
              const ok = await confirm({
                title: "Remove the file?",
                description: "It leaves the batch.",
                confirmLabel: "Remove file",
              });
              if (ok) {
                setItems((current) => current.filter((item) => item.id !== id));
              }
            }}
          />
          <ConfirmHost />
        </>
      );
    }
    const { user, rerender } = renderV1(<Asking progress={40} />, {
      // A modal dialog sets pointer-events: none on <body>.
      userEventOptions: { pointerEventsCheck: 0 },
    });
    await press(user, "Remove invoice.pdf");
    const dialog = await screen.findByRole("alertdialog", {
      name: "Remove the file?",
    });
    vi.setSystemTime(Date.now() + ANSWER_GUARD_MS);
    // Another row ticks while the dialog holds focus.
    rerender(<Asking progress={60} />);
    await user.click(
      within(dialog).getByRole("button", { name: "Remove file" }),
    );
    await waitFor(() => {
      expect(screen.queryByText("invoice.pdf")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Remove contract.pdf" }),
      );
    });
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
