import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { Button } from "@v1/components/ui/button";
import {
  CommandPalette,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
  MenuButton,
  SearchMenu,
} from "@v1/components/ui/menu";
import { Select } from "@v1/components/ui/select";
import { renderV1, type V1Harness } from "@v1/test";
import {
  type MouseEvent,
  type ReactElement,
  type ReactNode,
  StrictMode,
  useState,
} from "react";
import { describe, expect, it } from "vitest";
import { Drawer } from "./Drawer";
import { Popover, PopoverContent, PopoverTrigger } from "./Popover";

type User = V1Harness["user"];
type Case = Readonly<{ open: () => void }>;

const button = (name: string, hidden = false) =>
  screen.getByRole("button", { name, hidden });
const click = (user: User, name: string) => user.click(button(name));
const choose = async (user: User, role: string, name: string) =>
  user.click(await screen.findByRole(role, { name }));

/** Safari and Radix menus: a mouse click on the trigger does not focus it. */
const keepFocus = (event: MouseEvent) => event.preventDefault();

const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

/** A body that opens the inner overlay, which closes on Escape or through `close`. */
function WithInner({
  children,
  actions,
}: Readonly<{
  children: (open: () => void) => ReactNode;
  actions?: (close: () => void) => ReactNode;
}>) {
  const [open, setOpen] = useState(false);
  return (
    <>
      {children(() => setOpen(true))}
      <Drawer open={open} onOpenChange={setOpen} title="Inner">
        {actions?.(() => setOpen(false)) ?? "x"}
      </Drawer>
    </>
  );
}

function MenuCase({ open }: Case) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <MenuButton>Actions</MenuButton>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuItem onSelect={open}>Edit</DropdownMenuItem>
        <DropdownMenuSub>
          <DropdownMenuSubTrigger>More</DropdownMenuSubTrigger>
          <DropdownMenuSubContent>
            <DropdownMenuItem onSelect={open}>Rename</DropdownMenuItem>
          </DropdownMenuSubContent>
        </DropdownMenuSub>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Another control that names a panel, so a lookup that takes any match fails. */
function Decoy() {
  return (
    <Button aria-controls="somewhere-else" aria-expanded={false}>
      Decoy
    </Button>
  );
}

function PopoverCase({ open }: Case) {
  const [shown, setShown] = useState(false);
  const edit = () => {
    setShown(false);
    open();
  };
  return (
    <>
      <Decoy />
      <Popover open={shown} onOpenChange={setShown}>
        <PopoverTrigger asChild>
          <Button onMouseDown={keepFocus}>Profile</Button>
        </PopoverTrigger>
        <PopoverContent title="test3">
          <Button onClick={open}>Edit profile</Button>
          <Button onClick={edit}>Close and edit</Button>
        </PopoverContent>
      </Popover>
    </>
  );
}

const ITEMS = [{ id: "llama", label: "Llama" }];

function SearchMenuCase({ open }: Case) {
  return (
    <SearchMenu
      label="Models"
      trigger={<MenuButton>Pick model</MenuButton>}
      items={ITEMS}
      onSelect={open}
    />
  );
}

function PaletteCase({ open }: Case) {
  const [shown, setShown] = useState(false);
  return (
    <>
      <Button onClick={() => setShown(true)}>Search all</Button>
      <CommandPalette
        label="Commands"
        open={shown}
        onOpenChange={setShown}
        items={ITEMS}
        onSelect={open}
      />
    </>
  );
}

function SelectCase({ open }: Case) {
  return (
    <Select
      aria-label="Owner"
      options={[{ value: "new", label: "Add new" }]}
      onValueChange={open}
    />
  );
}

/** One overlay that closes and reopens in one task, on Continue or a press outside it. */
function Reopened() {
  const [open, setOpen] = useState(false);
  const reopen = () => {
    setOpen(false);
    void Promise.resolve().then(() => setOpen(true));
  };
  return (
    <>
      <Button onClick={() => setOpen(true)}>Start</Button>
      <Drawer
        open={open}
        onOpenChange={setOpen}
        onInteractOutside={(event) => {
          event.preventDefault();
          reopen();
        }}
        title="Inner"
      >
        <Button onClick={reopen}>Continue</Button>
      </Drawer>
    </>
  );
}

/** Two overlays; the first closes and the second opens in one task. */
function TwoInARow() {
  const [step, setStep] = useState(0);
  const next = () => {
    setStep(0);
    void Promise.resolve().then(() => setStep(2));
  };
  return (
    <>
      <Button onClick={() => setStep(1)}>Start</Button>
      <Drawer open={step === 1} title="First">
        <Button onClick={next}>Continue</Button>
      </Drawer>
      <Drawer open={step === 2} onOpenChange={() => setStep(0)} title="Inner">
        x
      </Drawer>
    </>
  );
}

/** A confirm whose "Yes" removes the rows it names, its opener included or not. */
function Revoke({ opener }: Readonly<{ opener: "removed" | "kept" }>) {
  const [rows, setRows] = useState(true);
  return (
    <WithInner
      actions={(close) => (
        <Button
          onClick={() => {
            setRows(false);
            close();
          }}
        >
          Yes
        </Button>
      )}
    >
      {(open) => (
        <>
          {rows || opener === "kept" ? (
            <Button onClick={open}>Revoke</Button>
          ) : null}
          {rows ? <p>Key 1</p> : null}
        </>
      )}
    </WithInner>
  );
}

type Opened = "by its trigger" | "through open";

/** An outer drawer, with the case in its body. */
function Outer({
  opened,
  children,
}: Readonly<{ opened: Opened; children: ReactNode }>) {
  const [open, setOpen] = useState(false);
  if (opened === "by its trigger") {
    return (
      <Drawer trigger={<Button>Details</Button>} title="Outer">
        {children}
      </Drawer>
    );
  }
  return (
    <>
      <Button onClick={() => setOpen(true)}>Details</Button>
      <Drawer open={open} onOpenChange={setOpen} title="Outer">
        {children}
      </Drawer>
    </>
  );
}

async function closeInner(user: User) {
  const inner = await screen.findByRole("dialog", { name: "Inner" });
  await waitFor(() => expect(inner).toContainElement(active()));
  await user.keyboard("{Escape}");
  await settle();
  expect(screen.queryByRole("dialog", { name: "Inner" })).toBeNull();
}

const active = () => document.activeElement as HTMLElement;

// A modal sets pointer-events: none on <body>; a press on the dim layer still reaches the document.
const OUTSIDE = { userEventOptions: { pointerEventsCheck: 0 } } as const;
const dimLayer = () =>
  [...document.querySelectorAll("[data-slot=drawer-scrim]")].at(-1) as Element;
const outer = () => screen.getByRole("dialog", { name: "Outer" });

const OPENERS: [
  name: string,
  body: (open: () => void) => ReactNode,
  act: (user: User) => Promise<void>,
  opener: () => HTMLElement,
][] = [
  [
    "a button",
    (open) => <Button onClick={open}>Edit</Button>,
    (user) => click(user, "Edit"),
    () => button("Edit"),
  ],
  [
    "a menu item",
    (open) => <MenuCase open={open} />,
    async (user) => {
      await click(user, "Actions");
      await choose(user, "menuitem", "Edit");
    },
    () => button("Actions"),
  ],
  [
    "a submenu item",
    (open) => <MenuCase open={open} />,
    async (user) => {
      await click(user, "Actions");
      await user.keyboard("{ArrowDown}{ArrowDown}{ArrowRight}");
      await screen.findByRole("menuitem", { name: "Rename" });
      await user.keyboard("{Enter}");
    },
    () => button("Actions"),
  ],
  [
    "a popover's button",
    (open) => <PopoverCase open={open} />,
    async (user) => {
      await click(user, "Profile");
      await click(user, "Edit profile");
    },
    () => button("Profile"),
  ],
  [
    "a popover that closes as it opens",
    (open) => <PopoverCase open={open} />,
    async (user) => {
      await click(user, "Profile");
      await click(user, "Close and edit");
    },
    () => button("Profile"),
  ],
  [
    "a search menu row",
    (open) => <SearchMenuCase open={open} />,
    async (user) => {
      await click(user, "Pick model");
      await choose(user, "option", "Llama");
    },
    () => button("Pick model"),
  ],
  [
    "a command palette row",
    (open) => <PaletteCase open={open} />,
    async (user) => {
      await click(user, "Search all");
      await choose(user, "option", "Llama");
    },
    () => button("Search all"),
  ],
  [
    "a select option",
    (open) => <SelectCase open={open} />,
    async (user) => {
      await user.click(screen.getByRole("combobox", { name: "Owner" }));
      await choose(user, "option", "Add new");
    },
    () => screen.getByRole("combobox", { name: "Owner" }),
  ],
];

describe.each<[string, (ui: ReactNode) => ReactNode]>([
  ["on the page", (ui) => ui],
  [
    "in a drawer opened by its trigger",
    (ui) => <Outer opened="by its trigger">{ui}</Outer>,
  ],
  [
    "in a drawer opened through open",
    (ui) => <Outer opened="through open">{ui}</Outer>,
  ],
  [
    "in a drawer, in StrictMode",
    (ui) => (
      <StrictMode>
        <Outer opened="through open">{ui}</Outer>
      </StrictMode>
    ),
  ],
])("useReturnFocus %s", (place, wrap) => {
  async function setup(ui: ReactNode, options = {}) {
    const { user } = renderV1(wrap(ui) as ReactElement, options);
    if (place !== "on the page") {
      await click(user, "Details");
    }
    return user;
  }

  it.each(OPENERS)("returns focus to %s", async (_name, body, act, opener) => {
    const user = await setup(<WithInner>{body}</WithInner>);
    await act(user);
    await closeInner(user);
    await waitFor(() => expect(opener()).toHaveFocus());
  });

  it("returns focus to the opener of an overlay that reopens in one task", async () => {
    const user = await setup(<Reopened />);
    await click(user, "Start");
    await click(user, "Continue");
    await closeInner(user);
    expect(button("Start")).toHaveFocus();
  });

  it("returns focus to the first opener of two overlays chained in one task", async () => {
    const user = await setup(<TwoInARow />);
    await click(user, "Start");
    await click(user, "Continue");
    await closeInner(user);
    expect(button("Start")).toHaveFocus();
  });

  it("returns focus to an opener that already had focus when pressed", async () => {
    const user = await setup(
      <WithInner>{(open) => <Button onClick={open}>Edit</Button>}</WithInner>,
    );
    await click(user, "Edit");
    await closeInner(user);
    await click(user, "Edit");
    await closeInner(user);
    expect(button("Edit")).toHaveFocus();
  });

  it("returns focus to the first opener of a chain it opened before", async () => {
    const user = await setup(<TwoInARow />);
    for (const _round of [1, 2]) {
      await click(user, "Start");
      await click(user, "Continue");
      await closeInner(user);
      expect(button("Start")).toHaveFocus();
    }
  });

  it("returns focus to the first opener of a chain a page control interrupted", async () => {
    const user = await setup(<TwoInARow />);
    await click(user, "Start");
    const stray = document.createElement("button");
    document.body.append(stray);
    act(() => stray.focus());
    stray.remove();
    await click(user, "Continue");
    await closeInner(user);
    expect(button("Start")).toHaveFocus();
  });

  it("returns focus to the opener of an overlay a press on its dim layer reopens", async () => {
    const user = await setup(<Reopened />, OUTSIDE);
    await click(user, "Start");
    await user.click(dimLayer());
    await closeInner(user);
    expect(button("Start")).toHaveFocus();
  });

  it("returns focus to an opener that stays when the overlay removes other rows", async () => {
    const user = await setup(<Revoke opener="kept" />);
    await click(user, "Revoke");
    await click(user, "Yes");
    await settle();
    expect(button("Revoke")).toHaveFocus();
  });
});

describe.each<Opened>([
  "by its trigger",
  "through open",
])("useReturnFocus in a drawer opened %s", (opened) => {
  it("returns focus to the drawer when the overlay removes its opener", async () => {
    const { user } = renderV1(
      <Outer opened={opened}>
        <Revoke opener="removed" />
      </Outer>,
    );
    await click(user, "Details");
    await click(user, "Revoke");
    await click(user, "Yes");
    await settle();
    expect(outer()).toHaveFocus();
  });

  it("returns focus to the opener over a panel Radix focused itself", async () => {
    const { user } = renderV1(
      <Outer opened={opened}>
        <Revoke opener="kept" />
      </Outer>,
    );
    await click(user, "Details");
    await click(user, "Revoke");
    fireEvent.click(button("Yes"));
    // Radix focuses a panel when a removed row leaves focus on the page.
    act(() => outer().focus());
    await settle();
    expect(button("Revoke")).toHaveFocus();
  });

  it("returns focus to the page's opener once the drawer closes too", async () => {
    const { user } = renderV1(
      <Outer opened={opened}>
        <WithInner>{(open) => <Button onClick={open}>Edit</Button>}</WithInner>
      </Outer>,
    );
    await click(user, "Details");
    await click(user, "Edit");
    await closeInner(user);
    await user.keyboard("{Escape}");
    await settle();
    expect(button("Details")).toHaveFocus();
  });
});

/** A page whose overlay action runs `act` as the overlay closes. */
function PageAction({
  act,
  children,
}: Readonly<{ act: () => void; children?: ReactNode }>) {
  return (
    <>
      <input aria-label="Search" />
      {children}
      <WithInner
        actions={(close) => (
          <Button
            onClick={() => {
              close();
              act();
            }}
          >
            Yes
          </Button>
        )}
      >
        {(open) => <Button onClick={open}>Edit</Button>}
      </WithInner>
    </>
  );
}

describe("useReturnFocus on close", () => {
  it("leaves focus where the page put it", async () => {
    const focusHeading = () =>
      void Promise.resolve().then(() => screen.getByText("Keys").focus());
    const { user } = renderV1(
      <PageAction act={focusHeading}>
        <h2 tabIndex={-1}>Keys</h2>
      </PageAction>,
    );
    await click(user, "Edit");
    await click(user, "Yes");
    await settle();
    expect(screen.getByText("Keys")).toHaveFocus();
  });

  it("leaves focus where the page put it for a drawer with a trigger", async () => {
    const { user } = renderV1(
      <>
        <Drawer trigger={<Button>Details</Button>} title="Inner">
          x
        </Drawer>
        <h2 tabIndex={-1}>Keys</h2>
      </>,
    );
    await click(user, "Details");
    fireEvent.keyDown(active(), { key: "Escape" });
    screen.getByText("Keys").focus();
    await settle();
    expect(screen.getByText("Keys")).toHaveFocus();
  });

  it("skips an opener that cannot take focus for the next one", async () => {
    const { user } = renderV1(
      <WithInner
        actions={(close) => (
          <Button
            onClick={() => {
              (button("Edit profile", true) as HTMLButtonElement).disabled =
                true;
              close();
            }}
          >
            Yes
          </Button>
        )}
      >
        {(open) => (
          <>
            <Button>Profile</Button>
            <section role="dialog" aria-label="Filters" tabIndex={-1}>
              <Button onClick={open}>Edit profile</Button>
            </section>
          </>
        )}
      </WithInner>,
    );
    await click(user, "Profile");
    await click(user, "Edit profile");
    await click(user, "Yes");
    await settle();
    expect(screen.getByRole("dialog", { name: "Filters" })).toHaveFocus();
  });

  it("does not return focus to a popover's trigger the user left for a plain row", async () => {
    function FilterAndRow() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <Popover>
            <PopoverTrigger asChild>
              <Button>Filter</Button>
            </PopoverTrigger>
            <PopoverContent title="Filters">
              <Button>Apply</Button>
            </PopoverContent>
          </Popover>
          {/* biome-ignore lint/a11y: a plain row that takes no focus */}
          <p onClick={() => setOpen(true)}>Row</p>
          <Drawer open={open} onOpenChange={setOpen} title="Inner">
            x
          </Drawer>
        </>
      );
    }
    const { user } = renderV1(<FilterAndRow />);
    await click(user, "Filter");
    await user.click(screen.getByText("Row"));
    await closeInner(user);
    expect(button("Filter")).not.toHaveFocus();
  });

  it("returns focus from a layer whose own control names it", async () => {
    const { user } = renderV1(
      <WithInner>
        {(open) => (
          <section role="dialog" aria-label="Filters" id="filters">
            <Button aria-controls="filters" onClick={open}>
              Edit
            </Button>
          </section>
        )}
      </WithInner>,
    );
    await click(user, "Edit");
    await closeInner(user);
    expect(button("Edit")).toHaveFocus();
  });

  it("finds a menu's trigger that has an id of its own", async () => {
    const { user } = renderV1(
      <WithInner>
        {(open) => (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <MenuButton id="own">Actions</MenuButton>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem onSelect={open}>Edit</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </WithInner>,
    );
    await click(user, "Actions");
    await choose(user, "menuitem", "Edit");
    await closeInner(user);
    expect(button("Actions")).toHaveFocus();
  });

  // A browser sends a press on the dim layer, which takes no pointer events, to <html>.
  it.each<[string, () => Element]>([
    ["the dim layer", dimLayer],
    ["the document", () => document.documentElement],
  ])("returns focus to the drawer when a press on %s asks to discard", async (_where, target) => {
    function Discard() {
      const [open, setOpen] = useState(false);
      const [confirm, setConfirm] = useState(false);
      return (
        <>
          <Button onClick={() => setOpen(true)}>Details</Button>
          <Drawer
            open={open}
            onOpenChange={() => setConfirm(true)}
            title="Outer"
          >
            <input aria-label="Name" />
          </Drawer>
          <Drawer open={confirm} onOpenChange={setConfirm} title="Inner">
            <Button onClick={() => setConfirm(false)}>Cancel</Button>
          </Drawer>
        </>
      );
    }
    const { user } = renderV1(<Discard />, OUTSIDE);
    await click(user, "Details");
    act(() => screen.getByRole("textbox", { name: "Name" }).focus());
    await user.pointer({ keys: "[MouseLeft]", target: target() });
    await screen.findByRole("dialog", { name: "Inner" });
    await click(user, "Cancel");
    await settle();
    expect(outer()).toContainElement(active());
    expect(active()).not.toBe(document.body);
  });
});
