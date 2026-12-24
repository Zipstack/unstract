import { useMutation } from "@tanstack/react-query";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { Button } from "@v1/components/ui/button";
import { Field, Input, SearchField } from "@v1/components/ui/form";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  MenuButton,
} from "@v1/components/ui/menu";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@v1/components/ui/navigation";
import { Radio, RadioGroup } from "@v1/components/ui/toggles/RadioGroup";
import { renderV1 } from "@v1/test";
import {
  type MouseEvent,
  type ReactNode,
  type SyntheticEvent,
  useState,
  useTransition,
} from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ANSWER_GUARD_MS, ConfirmHost } from "./ConfirmHost";
import { confirm } from "./confirm";
import {
  Dialog,
  DialogBody,
  DialogCancel,
  DialogContent,
  DialogFooter,
  DialogHeader,
  type DialogProps,
  DialogTrigger,
} from "./Dialog";

// A modal dialog sets pointer-events: none on <body>; clicks outside still reach the document.
const OUTSIDE = { userEventOptions: { pointerEventsCheck: 0 } } as const;

type SampleProps = Omit<DialogProps, "children"> &
  Readonly<{ children?: ReactNode; cancelFirst?: boolean }>;

function Sample({ children, cancelFirst, ...props }: SampleProps) {
  return (
    <Dialog {...props}>
      <DialogTrigger asChild>
        <Button>Open</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader
          title="New API deployment"
          description="Turns a workflow into an endpoint."
        />
        <DialogBody>{children}</DialogBody>
        <DialogFooter>
          <DialogCancel data-autofocus={cancelFirst || undefined} />
          <Button size="lg">Create</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

async function openSample(ui: ReactNode) {
  const result = renderV1(ui, OUTSIDE);
  const trigger = screen.getByRole("button", { name: "Open" });
  await result.user.click(trigger);
  return { ...result, trigger };
}

// Where a press on the dim layer lands: the page takes no pointer events under a modal.
const outside = () => document.documentElement;

const CLOSE_PATHS: Record<string, (user: UserEvent) => Promise<void>> = {
  Escape: (user) => user.keyboard("{Escape}"),
  "the close button": (user) =>
    user.click(screen.getByRole("button", { name: "Close" })),
  Cancel: (user) => user.click(screen.getByRole("button", { name: "Cancel" })),
  "an outside click": (user) => user.click(outside()),
};

describe("Dialog", () => {
  it("is named by its title and described by its description", async () => {
    await openSample(<Sample />);
    const dialog = screen.getByRole("dialog", { name: "New API deployment" });
    expect(dialog).toHaveAccessibleDescription(
      "Turns a workflow into an endpoint.",
    );
  });

  it.each(
    Object.keys(CLOSE_PATHS),
  )("closes on %s and returns focus to the trigger", async (path) => {
    const { user, trigger } = await openSample(<Sample />);
    await CLOSE_PATHS[path](user);
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it("stays open on an outside click when not dismissible, but Escape closes it", async () => {
    const { user } = await openSample(<Sample dismissible={false} />);
    await CLOSE_PATHS["an outside click"](user);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("has no close button when its header is not closable", () => {
    renderV1(
      <Dialog defaultOpen>
        <DialogContent>
          <DialogHeader title="Choose a product" closable={false} />
        </DialogContent>
      </Dialog>,
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
  });

  it("ignores every close path while busy and turns Close and Cancel off", async () => {
    const { user } = await openSample(<Sample busy />);
    for (const close of Object.values(CLOSE_PATHS)) {
      await close(user);
    }
    expect(screen.getByRole("dialog")).toHaveAttribute("aria-busy", "true");
    for (const name of ["Close", "Cancel"]) {
      const off = screen.getByRole("button", { name });
      expect(off).toHaveAttribute("aria-disabled", "true");
      expect(off).toBeEnabled();
    }
  });

  it("does not run Cancel's own onClick while busy", async () => {
    const onClick = vi.fn();
    const content = (busy: boolean) => (
      <Dialog open busy={busy}>
        <DialogContent aria-describedby={undefined}>
          <DialogHeader title="Export" />
          <DialogCancel onClick={onClick} />
        </DialogContent>
      </Dialog>
    );
    const { user, rerender } = renderV1(content(true), OUTSIDE);
    const cancel = screen.getByRole("button", { name: "Cancel" });
    await user.click(cancel);
    cancel.focus();
    await user.keyboard("{Enter} ");
    expect(onClick).not.toHaveBeenCalled();
    rerender(content(false));
    await user.click(cancel);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("asks beforeClose on every close path and stays open on no", async () => {
    const beforeClose = vi.fn(() => false);
    const { user } = await openSample(<Sample beforeClose={beforeClose} />);
    for (const close of Object.values(CLOSE_PATHS)) {
      await close(user);
    }
    expect(beforeClose).toHaveBeenCalledTimes(4);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    beforeClose.mockReturnValue(true);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes on an outside click under an ancestor that stops clicks", async () => {
    const stop = (event: SyntheticEvent) => event.stopPropagation();
    const { user } = await openSample(
      // biome-ignore lint/a11y: stands in for a table's action cell
      <div onClick={stop} onMouseDown={stop} onPointerUp={stop}>
        <Sample />
      </div>,
    );
    // The dim layer takes no press, so a press lands on <html>, outside that ancestor.
    expect(document.body.style.pointerEvents).toBe("none");
    const scrim = document.querySelector("[data-slot=dialog-scrim]");
    expect(scrim?.className).not.toContain("pointer-events");
    await user.click(outside());
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("lets a press outside move focus only while it is closed, and a press inside always", async () => {
    const { user } = await openSample(<Sample />);
    const press = (target: Element) => fireEvent.mouseDown(target);
    expect(press(outside())).toBe(false);
    expect(press(screen.getByRole("button", { name: "Create" }))).toBe(true);
    await user.keyboard("{Escape}");
    expect(press(outside())).toBe(true);
  });

  it("has a body the keyboard can reach to scroll it", async () => {
    const { user } = await openSample(<Sample>Text</Sample>);
    const body = screen.getByRole("region", { name: "Content" });
    expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
    await user.tab();
    expect(body).toHaveFocus();
  });

  it("does not lock scrolling, so a popover opened from it can scroll", async () => {
    await openSample(<Sample />);
    expect(document.body).not.toHaveAttribute("data-scroll-locked");
  });

  it("says so under the header when beforeClose throws, until it closes", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const beforeClose = vi.fn().mockRejectedValueOnce(new Error("save failed"));
    const { user, trigger } = await openSample(
      <Sample beforeClose={beforeClose.mockReturnValue(true)} />,
    );
    await user.keyboard("{Escape}");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This could not be closed. Try again.");
    // Outside the scrolling body, so it is in view wherever the body is scrolled.
    expect(alert.closest("[data-slot=dialog-body]")).toBeNull();
    // A tab stop, so the keyboard can scroll a long one.
    expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
    await user.tab();
    expect(alert).toHaveFocus();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await user.click(trigger);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("focuses the body's first field when it opens", async () => {
    await openSample(
      <Sample>
        <Field id="t-name" label="Display name">
          <Input />
        </Field>
      </Sample>,
    );
    expect(screen.getByRole("textbox", { name: "Display name" })).toHaveFocus();
  });

  it("focuses the control marked data-autofocus first", async () => {
    await openSample(
      <Sample cancelFirst>
        <Field id="t-name" label="Display name">
          <Input />
        </Field>
      </Sample>,
    );
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
  });

  it("skips a disabled data-autofocus control for the body's first field", async () => {
    await openSample(
      <Sample>
        <Field id="t-name" label="Display name">
          <Input />
        </Field>
        <Button data-autofocus disabled>
          Test
        </Button>
      </Sample>,
    );
    expect(screen.getByRole("textbox", { name: "Display name" })).toHaveFocus();
  });

  it("keeps focus in the dialog when no marked or body control can take it", async () => {
    await openSample(
      <Sample>
        <Button data-autofocus disabled>
          Test
        </Button>
      </Sample>,
    );
    expect(screen.getByRole("dialog")).toContainElement(
      document.activeElement as HTMLElement,
    );
  });

  it.each([
    [
      "radio group",
      <RadioGroup key="g" label="Model" defaultValue="claude">
        <Radio value="gpt" label="GPT" />
        <Radio value="claude" label="Claude" />
      </RadioGroup>,
      () => screen.getByRole("radio", { name: "Claude" }),
    ],
    [
      "tabs",
      <Tabs key="t" defaultValue="b">
        <TabsList aria-label="Views">
          <TabsTrigger value="a">Alpha</TabsTrigger>
          <TabsTrigger value="b">Beta</TabsTrigger>
        </TabsList>
        <TabsContent value="b">Beta panel</TabsContent>
      </Tabs>,
      () => screen.getByRole("tab", { name: "Beta" }),
    ],
  ])("focuses a %s's active item when it is the body's first control", async (_, body, active) => {
    await openSample(<Sample>{body}</Sample>);
    expect(active()).toHaveFocus();
  });

  it("lets a filled SearchField clear on Escape before closing", async () => {
    const { user } = await openSample(
      <Sample>
        <SearchField aria-label="Search keys" />
      </Sample>,
    );
    await user.type(screen.getByRole("searchbox"), "ci");
    await user.keyboard("{Escape}");
    expect(screen.getByRole("searchbox")).toHaveValue("");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

type SaveProps = Readonly<{ save: () => Promise<void> }>;

// Forms whose guard saves before it says yes, showing busy meanwhile: from a mutation, a transition and a state.
function MutationForm({ save }: SaveProps) {
  const { isPending, mutateAsync } = useMutation({ mutationFn: save });
  const beforeClose = async () => {
    await mutateAsync();
    return true;
  };
  return <Sample busy={isPending} beforeClose={beforeClose} />;
}

function TransitionForm({ save }: SaveProps) {
  const [saving, startTransition] = useTransition();
  const beforeClose = () =>
    new Promise<boolean>((resolve) => {
      startTransition(async () => {
        await save();
        resolve(true);
      });
    });
  return <Sample busy={saving} beforeClose={beforeClose} />;
}

function SavingForm({ save }: SaveProps) {
  const [saving, setSaving] = useState(false);
  const beforeClose = async () => {
    setSaving(true);
    try {
      await save();
      return true;
    } finally {
      setSaving(false);
    }
  };
  return <Sample busy={saving} beforeClose={beforeClose} />;
}

const AT_ONCE = () => Promise.resolve();
const LATER = () => new Promise<void>((done) => setTimeout(done, 20));

it.each([
  ["a state", "at once", SavingForm, AT_ONCE],
  ["a state", "later", SavingForm, LATER],
  ["a mutation", "at once", MutationForm, AT_ONCE],
  ["a mutation", "later", MutationForm, LATER],
  ["a transition", "at once", TransitionForm, AT_ONCE],
  ["a transition", "later", TransitionForm, LATER],
])("saves once and closes when its guard, busy from %s, says yes %s", async (_from, _when, Form, work) => {
  const save = vi.fn(work);
  const { user, trigger } = await openSample(<Form save={save} />);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(save).toHaveBeenCalledOnce();
  expect(trigger).toHaveFocus();
});

it("stays open, with its error, when the save its guard awaits fails", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  const save = vi.fn(() =>
    LATER().then(() => Promise.reject(new Error("500"))),
  );
  const { user } = await openSample(<MutationForm save={save} />);
  await user.keyboard("{Escape}");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This could not be closed. Try again.",
  );
  await act(LATER);
  expect(screen.getByRole("dialog")).not.toHaveAttribute("aria-busy");
});

function RefusingForm({ save }: SaveProps) {
  const [saving, setSaving] = useState(false);
  const beforeClose = async () => {
    setSaving(true);
    await save();
    setSaving(false);
    return false;
  };
  return <Sample busy={saving} beforeClose={beforeClose} />;
}

it.each([
  "Cancel",
  "Close",
])("keeps focus on %s while the close it asked for saves, and after a no", async (name) => {
  let finish: () => void = () => undefined;
  const save = () =>
    new Promise<void>((done) => {
      finish = done;
    });
  const { user } = await openSample(<RefusingForm save={save} />);
  const button = screen.getByRole("button", { name });
  button.focus();
  await user.keyboard("{Enter}");
  expect(button).toHaveAttribute("aria-disabled", "true");
  expect(button).toHaveFocus();
  await act(async () => finish());
  expect(button).not.toHaveAttribute("aria-disabled");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(button).toHaveFocus();
});

function OpenedFromMenu() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <MenuButton>Actions</MenuButton>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuItem onSelect={() => setOpen(true)}>
            Edit
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent aria-describedby={undefined}>
          <DialogHeader title="Edit deployment" />
        </DialogContent>
      </Dialog>
    </>
  );
}

it("returns focus to its trigger when the click on it took no focus", async () => {
  const keepFocus = (event: MouseEvent) => event.preventDefault();
  const { user } = renderV1(
    <>
      <input aria-label="Search" />
      <Dialog>
        <DialogTrigger asChild>
          <Button onMouseDown={keepFocus}>Open</Button>
        </DialogTrigger>
        <DialogContent aria-describedby={undefined}>
          <DialogHeader title="New API deployment" />
        </DialogContent>
      </Dialog>
    </>,
  );
  act(() => screen.getByRole("textbox", { name: "Search" }).focus());
  const trigger = screen.getByRole("button", { name: "Open" });
  await user.click(trigger);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(trigger).toHaveFocus());
});

it("returns focus to where it was when the trigger's click did not open it", async () => {
  const keepFocus = (event: MouseEvent) => event.preventDefault();
  function Page() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <input aria-label="Search" />
        <Button onClick={() => setOpen(true)}>Elsewhere</Button>
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogTrigger onMouseDown={keepFocus} onClick={keepFocus}>
            Open
          </DialogTrigger>
          <DialogContent aria-describedby={undefined}>
            <DialogHeader title="New API deployment" />
          </DialogContent>
        </Dialog>
      </>
    );
  }
  const { user } = renderV1(<Page />);
  await user.click(screen.getByRole("button", { name: "Open" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
  await user.click(elsewhere);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(elsewhere).toHaveFocus());
});

it("returns focus to the menu's trigger when a menu item opened it", async () => {
  const { user } = renderV1(<OpenedFromMenu />);
  const trigger = screen.getByRole("button", { name: "Actions" });
  await user.click(trigger);
  await user.click(screen.getByRole("menuitem", { name: "Edit" }));
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(trigger).toHaveFocus());
});

describe("a dirty form guarded by confirm()", () => {
  // Only Date is faked, so the confirm's answer guard can be passed without waiting.
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const discard = () =>
    confirm({
      tone: "destructive",
      title: "Discard unsaved changes?",
      description: "Your edits to this deployment are not saved.",
      consequence: "They are lost when the dialog closes.",
      confirmLabel: "Discard",
    });

  async function openGuarded(path = "Escape") {
    const opened = await openSample(
      <>
        <Sample beforeClose={discard}>
          <Field id="g-name" label="Display name">
            <Input />
          </Field>
        </Sample>
        <ConfirmHost />
      </>,
    );
    await CLOSE_PATHS[path]?.(opened.user);
    await screen.findByRole("alertdialog", {
      name: "Discard unsaved changes?",
    });
    vi.setSystemTime(Date.now() + ANSWER_GUARD_MS);
    return opened;
  }

  it("keeps focus in the form when the error it was on gives way to the confirm", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    let asked = 0;
    const beforeClose = () => {
      asked += 1;
      if (asked === 1) {
        throw new Error("check failed");
      }
      return discard();
    };
    const { user } = await openSample(
      <>
        <Sample beforeClose={beforeClose} />
        <ConfirmHost />
      </>,
    );
    await user.keyboard("{Escape}");
    const alert = await screen.findByRole("alert");
    act(() => alert.focus());
    await user.keyboard("{Escape}");
    await screen.findByRole("alertdialog");
    vi.setSystemTime(Date.now() + ANSWER_GUARD_MS);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    await waitFor(() =>
      expect(screen.getByRole("dialog")).toContainElement(
        document.activeElement as HTMLElement,
      ),
    );
  });

  it("closes both and returns focus to the trigger on Discard", async () => {
    const { user, trigger } = await openGuarded();
    await user.click(screen.getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it.each(
    Object.keys(CLOSE_PATHS),
  )("keeps the form open, with focus inside it, on Cancel after %s", async (path) => {
    const { user } = await openGuarded(path);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() =>
      expect(
        screen.queryByRole("alertdialog", { name: "Discard unsaved changes?" }),
      ).toBeNull(),
    );
    const form = screen.getByRole("dialog", { name: "New API deployment" });
    const focusInForm = () =>
      expect(form).toContainElement(document.activeElement as HTMLElement);
    await waitFor(focusInForm);
    // The confirm that closed leaves the form's own rule in place.
    await user.pointer({ keys: "[MouseLeft>]", target: outside() });
    focusInForm();
  });
});
