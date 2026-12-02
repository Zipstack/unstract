import { act, screen, waitFor } from "@testing-library/react";
import { Button } from "@v1/components/ui/button";
import { Toaster } from "@v1/components/ui/feedback";
import { toast } from "@v1/lib/notify";
import { renderV1, type V1Harness } from "@v1/test";
import { createRef, type MouseEvent, useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { Drawer, type DrawerProps, DrawerSection } from "./Drawer";

function DetailDrawer(props: Partial<DrawerProps>) {
  return (
    <Drawer
      trigger={<Button>Details</Button>}
      title="health-monitoring API"
      description="API deployment · owner ritwik"
      actions={
        <>
          <Button>View logs</Button>
          <Button variant="outline">Postman</Button>
        </>
      }
      {...props}
    >
      <DrawerSection title="Last 5 runs" meta="all five succeeded">
        <a href="#runs">Open runs</a>
      </DrawerSection>
    </Drawer>
  );
}

/** A drawer another control opens through `open`. */
function RowDrawer() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>Open row</Button>
      <Drawer open={open} onOpenChange={setOpen} title="Row detail">
        <p>Detail</p>
      </Drawer>
    </>
  );
}

/** A drawer rendered only while open, so closing it unmounts it. */
function MountedWhileOpen() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>Open row</Button>
      {open ? (
        <Drawer open onOpenChange={setOpen} title="Row detail">
          <p>Detail</p>
        </Drawer>
      ) : null}
    </>
  );
}

/** An uncontrolled drawer without a trigger, rendered only while a row is selected. */
function SelectedRow() {
  const [selected, setSelected] = useState(false);
  return (
    <>
      <Button onClick={() => setSelected(true)}>Open row</Button>
      {selected ? (
        <Drawer defaultOpen onOpenChange={setSelected} title="Row detail">
          <p>Detail</p>
        </Drawer>
      ) : null}
    </>
  );
}

/** A drawer opened while focus is on nothing, as after a click on a plain row. */
function RowDetail({ open }: Readonly<{ open: boolean }>) {
  return (
    <>
      <input aria-label="Search" />
      <p>Row text</p>
      <Drawer open={open} title="Row detail">
        <p>Detail</p>
      </Drawer>
    </>
  );
}

type User = V1Harness["user"];

/** Throws when closed: user-event would click its last target for a null one. */
function scrim(): HTMLElement {
  const layer = document.querySelector<HTMLElement>("[data-slot=drawer-scrim]");
  if (!layer) {
    throw new Error("the drawer is closed");
  }
  return layer;
}

// A modal Radix dialog sets pointer-events: none on <body>; clicks outside still reach the document.
const OUTSIDE = { userEventOptions: { pointerEventsCheck: 0 } } as const;

async function openDrawer(props: Partial<DrawerProps> = {}) {
  const harness = renderV1(<DetailDrawer {...props} />, OUTSIDE);
  const trigger = screen.getByRole("button", { name: "Details" });
  await harness.user.click(trigger);
  return { ...harness, trigger };
}

describe("Drawer", () => {
  it("opens as a named, described dialog with its sections and actions", async () => {
    await openDrawer();
    const drawer = screen.getByRole("dialog", {
      name: "health-monitoring API",
    });
    expect(drawer).toHaveAccessibleDescription("API deployment · owner ritwik");
    expect(
      screen.getByRole("heading", { level: 3, name: "Last 5 runs" }),
    ).toBeInTheDocument();
    expect(screen.getByText("all five succeeded")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "View logs" })).toBeVisible();
  });

  it("traps focus: Tab cycles inside the drawer", async () => {
    const { user } = await openDrawer();
    const close = screen.getByRole("button", { name: "Close" });
    expect(close).toHaveFocus();
    await user.tab();
    // The body scrolls, so it is a tab stop of its own (WCAG 2.1.1).
    expect(
      screen.getByRole("region", { name: "health-monitoring API" }),
    ).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("link", { name: "Open runs" })).toHaveFocus();
    await user.tab();
    await user.tab();
    expect(screen.getByRole("button", { name: "Postman" })).toHaveFocus();
    await user.tab();
    expect(close).toHaveFocus();
    await user.tab({ shift: true });
    expect(screen.getByRole("button", { name: "Postman" })).toHaveFocus();
  });

  it.each<[string, (user: User) => Promise<void>]>([
    ["Escape", (user) => user.keyboard("{Escape}")],
    [
      "the close button",
      (user) => user.click(screen.getByRole("button", { name: "Close" })),
    ],
    ["a click on the dim layer", (user) => user.click(scrim())],
  ])("closes on %s and returns focus to the trigger", async (_how, close) => {
    const { user, trigger } = await openDrawer();
    await close(user);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("does not lock page scroll", async () => {
    await openDrawer();
    expect(document.body).not.toHaveAttribute("data-scroll-locked");
    expect(document.body.style.overflow).toBe("");
  });

  it("is 480 wide by default", async () => {
    await openDrawer();
    expect(screen.getByRole("dialog")).toHaveClass("ui:w-120");
  });

  it("is 640 wide at lg", async () => {
    await openDrawer({ size: "lg" });
    expect(screen.getByRole("dialog")).toHaveClass("ui:w-160");
  });

  it("stays open while busy", async () => {
    const { user } = await openDrawer({ busy: true });
    await user.keyboard("{Escape}");
    await user.click(scrim());
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close" })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
  });

  it("has no description when none is given", async () => {
    await openDrawer({ description: undefined });
    expect(screen.getByRole("dialog")).not.toHaveAttribute("aria-describedby");
  });

  it("is controlled through open and onOpenChange, without a trigger", async () => {
    const onOpenChange = vi.fn();
    const { user } = renderV1(
      <DetailDrawer trigger={undefined} open onOpenChange={onOpenChange} />,
    );
    await user.keyboard("{Escape}");
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("shows a leading logo and a badge in the header", async () => {
    await openDrawer({
      leading: <span data-testid="logo" />,
      badge: <span>Success</span>,
    });
    expect(screen.getByTestId("logo")).toBeInTheDocument();
    expect(screen.getByText("Success")).toBeInTheDocument();
  });

  it("leaves out the action bar when there are no actions", async () => {
    await openDrawer({ actions: undefined });
    expect(document.querySelector("[data-slot=overlay-footer]")).toBeNull();
  });

  it("returns focus to the control that opened it without a trigger", async () => {
    const { user } = renderV1(<RowDrawer />);
    const row = screen.getByRole("button", { name: "Open row" });
    await user.click(row);
    expect(screen.getByRole("dialog", { name: "Row detail" })).toBeVisible();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(row).toHaveFocus();
  });

  it("reports opening and closing when uncontrolled", async () => {
    const onOpenChange = vi.fn();
    const { user } = await openDrawer({ onOpenChange });
    expect(onOpenChange).toHaveBeenLastCalledWith(true);
    await user.keyboard("{Escape}");
    expect(onOpenChange).toHaveBeenLastCalledWith(false);
  });

  it("keeps a toast raised while open above it, clickable, and first to close on Escape", async () => {
    const { user } = renderV1(
      <>
        <Toaster />
        <DetailDrawer />
      </>,
    );
    await user.click(screen.getByRole("button", { name: "Details" }));
    act(() => {
      toast.error("Save failed");
    });
    const viewport = screen.getByText("Save failed").closest("ol");
    expect(viewport).toHaveClass("ui:z-1600");
    expect(scrim()).toHaveClass("ui:z-50");

    const dismiss = { name: "Dismiss notification", hidden: true };
    await user.click(screen.getByRole("button", dismiss));
    expect(screen.queryByText("Save failed")).toBeNull();
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    act(() => {
      toast.error("Save failed again");
    });
    await user.keyboard("{Escape}");
    expect(screen.queryByText("Save failed again")).toBeNull();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("returns focus to its opener when it unmounts as it closes", async () => {
    const { user } = renderV1(<MountedWhileOpen />);
    const row = screen.getByRole("button", { name: "Open row" });
    await user.click(row);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(row).toHaveFocus());
  });

  it("returns focus to its opener when uncontrolled and without a trigger", async () => {
    const { user } = renderV1(<SelectedRow />);
    const row = screen.getByRole("button", { name: "Open row" });
    await user.click(row);
    expect(screen.getByRole("dialog", { name: "Row detail" })).toBeVisible();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(row).toHaveFocus());
  });

  it("forgets an opener once it has returned focus there", async () => {
    const { user, rerender } = renderV1(<RowDetail open={false} />);
    const search = screen.getByRole("textbox", { name: "Search" });
    await user.click(search);
    rerender(<RowDetail open />);
    rerender(<RowDetail open={false} />);
    await waitFor(() => expect(search).toHaveFocus());
    // Opened again from a plain row: focus does not jump back to the search.
    await user.click(screen.getByText("Row text"));
    rerender(<RowDetail open />);
    rerender(<RowDetail open={false} />);
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(search).not.toHaveFocus();
  });

  it("does not send focus to a page control the user left for a plain row", async () => {
    const { user, rerender } = renderV1(<RowDetail open={false} />);
    const search = screen.getByRole("textbox", { name: "Search" });
    await user.click(search);
    // A click on plain text moves focus to nothing.
    await user.click(screen.getByText("Row text"));
    rerender(<RowDetail open />);
    rerender(<RowDetail open={false} />);
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(search).not.toHaveFocus();
  });

  it("keeps the toast list taking clicks while it holds a toast shown before it opened", async () => {
    const { user } = renderV1(
      <>
        <Toaster />
        <DetailDrawer />
      </>,
    );
    act(() => {
      toast.success("Saved");
    });
    await user.click(screen.getByRole("button", { name: "Details" }));
    const viewport = screen.getByText("Saved").closest("ol");
    // Radix leaves the older toast without pointer events; the list behind it takes them.
    expect(viewport).toHaveClass("ui:has-[li]:pointer-events-auto");
  });

  it("passes other props on to the panel", async () => {
    const ref = createRef<HTMLDivElement>();
    const { trigger } = await openDrawer({
      "data-testid": "api-detail-drawer",
      id: "api-detail",
      "aria-busy": true,
      ref,
    } as Partial<DrawerProps>);
    const drawer = screen.getByRole("dialog");
    expect(screen.getByTestId("api-detail-drawer")).toBe(drawer);
    expect(drawer).toHaveAttribute("aria-busy", "true");
    expect(ref.current).toBe(drawer);
    expect(drawer).toHaveAttribute("id", "api-detail");
    expect(trigger).toHaveAttribute("aria-controls", "api-detail");
  });

  it("names no panel from its trigger while closed", async () => {
    const { user, trigger } = await openDrawer({ id: "api-detail" });
    await user.keyboard("{Escape}");
    expect(trigger).not.toHaveAttribute("aria-controls");
  });

  it("returns focus to its trigger when the click on it took no focus", async () => {
    const keepFocus = (event: MouseEvent) => event.preventDefault();
    const { user } = renderV1(
      <>
        <input aria-label="Search" />
        <DetailDrawer
          trigger={<Button onMouseDown={keepFocus}>Details</Button>}
        />
      </>,
    );
    act(() => screen.getByRole("textbox", { name: "Search" }).focus());
    const trigger = screen.getByRole("button", { name: "Details" });
    await user.click(trigger);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it("returns focus to its opener when uncontrolled and it stays mounted", async () => {
    function StaysMounted() {
      const [mounted, setMounted] = useState(false);
      return (
        <>
          <Button onClick={() => setMounted(true)}>Open row</Button>
          {mounted ? (
            <Drawer defaultOpen title="Row detail">
              x
            </Drawer>
          ) : null}
        </>
      );
    }
    const { user } = renderV1(<StaysMounted />);
    const row = screen.getByRole("button", { name: "Open row" });
    await user.click(row);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(row).toHaveFocus());
  });

  it("points the trigger at the panel when no id is given", async () => {
    const { trigger } = await openDrawer();
    expect(trigger).toHaveAttribute(
      "aria-controls",
      screen.getByRole("dialog").id,
    );
  });

  it("keeps its id and name when the caller passes undefined ones", async () => {
    const { trigger } = await openDrawer({
      id: undefined,
      "aria-labelledby": undefined,
      "aria-describedby": undefined,
    });
    const drawer = screen.getByRole("dialog", {
      name: "health-monitoring API",
    });
    expect(drawer).toHaveAccessibleDescription("API deployment · owner ritwik");
    expect(drawer.id).not.toBe("");
    expect(trigger).toHaveAttribute("aria-controls", drawer.id);
  });

  it("names its own id from a controlled trigger only while open", () => {
    const controlled = (open: boolean) => (
      <DetailDrawer open={open} id="api-detail" />
    );
    const { rerender } = renderV1(controlled(false));
    const trigger = screen.getByText("Details");
    expect(trigger).not.toHaveAttribute("aria-controls");
    rerender(controlled(true));
    expect(trigger).toHaveAttribute("aria-controls", "api-detail");
  });

  it("lets onOpenAutoFocus pick the first focus", async () => {
    await openDrawer({
      onOpenAutoFocus: (event) => {
        event.preventDefault();
        screen.getByRole("button", { name: "View logs" }).focus();
      },
    });
    expect(screen.getByRole("button", { name: "View logs" })).toHaveFocus();
  });

  it("runs the caller's dismiss handlers, which may keep it open", async () => {
    const keep = vi.fn((event: Event) => event.preventDefault());
    const { user } = await openDrawer({
      onEscapeKeyDown: keep,
      onInteractOutside: keep,
    });
    await user.keyboard("{Escape}");
    expect(keep).toHaveBeenCalledOnce();
    await user.click(scrim());
    expect(keep.mock.calls.length).toBeGreaterThan(1);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("stays open while busy when the caller has dismiss handlers too", async () => {
    const { user } = await openDrawer({
      busy: true,
      onEscapeKeyDown: () => undefined,
      onInteractOutside: () => undefined,
    });
    await user.keyboard("{Escape}");
    await user.click(scrim());
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("takes no aria-label, and no section meta without a title", () => {
    const base = { title: "x", children: "x" };
    // @ts-expect-error the title names the drawer
    const labelled = <Drawer {...base} aria-label="y" />;
    // @ts-expect-error the meta sits beside the title
    const meta = <DrawerSection meta="11 workflows" />;
    expect([labelled, meta]).toHaveLength(2);
  });

  it("takes no asChild, forceMount or onCloseAutoFocus", () => {
    const noop = () => undefined;
    const base = { title: "x", children: "x" };
    // @ts-expect-error the panel renders its own surface
    const slotted = <Drawer {...base} asChild />;
    // @ts-expect-error the panel renders through its own portal
    const forced = <Drawer {...base} forceMount />;
    // @ts-expect-error the drawer returns focus itself
    const focus = <Drawer {...base} onCloseAutoFocus={noop} />;
    expect([slotted, forced, focus]).toHaveLength(3);
  });

  it("takes text only as its title", () => {
    // @ts-expect-error the title is text; an undefined one does not compile
    const untitled = <Drawer title={undefined}>x</Drawer>;
    expect(untitled).toBeTruthy();
  });
});
