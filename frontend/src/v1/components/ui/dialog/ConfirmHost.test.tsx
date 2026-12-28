import { act, render, screen, waitFor, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { Button } from "@v1/components/ui/button";
import { setNotifier } from "@v1/lib/notify";
import { renderV1 } from "@v1/test";
import {
  Fragment,
  lazy,
  type ReactNode,
  Suspense,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  onTestFinished,
  vi,
} from "vitest";
import {
  ANSWER_GUARD_MS,
  ConfirmHost,
  type ConfirmHostProps,
} from "./ConfirmHost";
import {
  type ConfirmOptions,
  confirm,
  type DestructiveConfirm,
} from "./confirm";

// A modal dialog sets pointer-events: none on <body>; clicks outside still reach the document.
const OUTSIDE = { userEventOptions: { pointerEventsCheck: 0 } } as const;

// Only Date is faked, so the answer guard can be passed without waiting.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
});
afterEach(() => {
  vi.useRealTimers();
});
const passGuard = () => vi.setSystemTime(Date.now() + ANSWER_GUARD_MS);

const STANDARD: ConfirmOptions = {
  title: "Regenerate the API key?",
  description: "The current key stops working.",
  confirmLabel: "Regenerate key",
};

const SECOND: ConfirmOptions = {
  ...STANDARD,
  title: "Regenerate the next key?",
};

const DESTRUCTIVE: DestructiveConfirm = {
  tone: "destructive",
  title: "Delete “Invoice API”?",
  description: "The endpoint stops responding immediately.",
  consequence: "This cannot be undone.",
  confirmLabel: "Delete deployment",
};

const blocked = (onSelect: () => void): ConfirmOptions => ({
  tone: "blocked",
  title: "Invoice Vendor Lookup cannot be deleted",
  reason: "Unlink it from its project first.",
  link: { label: "Open project", onSelect },
});

/** Renders the host and an opener that asks every request in one click. */
function setup(...requests: ConfirmOptions[]) {
  const answers: boolean[] = [];
  const onAsk = () => {
    for (const options of requests) {
      void confirm(options).then((ok) => answers.push(ok));
    }
  };
  const result = renderV1(
    <>
      <Button onClick={onAsk}>Ask</Button>
      <ConfirmHost />
    </>,
    OUTSIDE,
  );
  const opener = screen.getByRole("button", { name: "Ask" });
  return { ...result, answers, opener };
}

/** An action the test settles, and a host whose scope the test can change. */
function setupRunning(props: ConfirmHostProps = {}) {
  let finish: () => void = () => undefined;
  let fail: (error: Error) => void = () => undefined;
  const action = () =>
    new Promise<void>((resolve, reject) => {
      finish = resolve;
      fail = reject;
    });
  const answers: boolean[] = [];
  const ask = () =>
    void confirm({ ...DESTRUCTIVE, action }).then((ok) => answers.push(ok));
  const view = (scope: string) => (
    <>
      <Button onClick={ask}>Ask</Button>
      <ConfirmHost {...props} scope={scope} />
    </>
  );
  const result = renderV1(view("/1"), OUTSIDE);
  return {
    ...result,
    answers,
    move: (scope: string) => result.rerender(view(scope)),
    finish: () => act(async () => finish()),
    fail: (error: Error) => act(async () => fail(error)),
  };
}

/** Records every toast. */
function spyOnToasts() {
  const show = vi.fn(() => "toast");
  onTestFinished(setNotifier({ show, dismiss: () => undefined }));
  return show;
}

async function shown(title: string) {
  const dialog = await screen.findByRole("alertdialog", { name: title });
  passGuard();
  return dialog;
}

async function ask(user: UserEvent, opener: HTMLElement, title: string) {
  await user.click(opener);
  return shown(title);
}

/** Content that suspends until the test loads it, or fails it. */
function lateContent() {
  let resolve: (module: { default: () => ReactNode }) => void = () => undefined;
  let reject: (error: Error) => void = () => undefined;
  const Content = lazy(
    () =>
      new Promise<{ default: () => ReactNode }>((done, failed) => {
        resolve = done;
        reject = failed;
      }),
  );
  return {
    node: <Content />,
    load: () => act(async () => resolve({ default: () => <b>Loaded</b> })),
    fail: () => act(async () => reject(new Error("no chunk"))),
  };
}

/** Asks `base` with `parts` in place, on a page whose boundary holds the host too, as in V1App. */
async function askLate(
  parts: Readonly<Record<string, ReactNode>>,
  base: ConfirmOptions = DESTRUCTIVE,
) {
  const answers: boolean[] = [];
  const options = { ...base, ...parts } as ConfirmOptions;
  const onAsk = () => void confirm(options).then((ok) => answers.push(ok));
  const { user } = renderV1(
    <Suspense fallback={null}>
      <Button onClick={onAsk}>Ask</Button>
      <ConfirmHost />
    </Suspense>,
    OUTSIDE,
  );
  const dialog = await ask(user, button("Ask"), base.title);
  return { user, dialog, answers };
}

// Where a press on the dim layer lands: the page takes no pointer events under a modal.
const outside = () => document.documentElement;
const button = (name: string) => screen.getByRole("button", { name });

describe("ConfirmHost", () => {
  it("resolves true on the action button and returns focus to the opener", async () => {
    const { user, opener, answers } = setup(STANDARD);
    await ask(user, opener, STANDARD.title);
    expect(button("Regenerate key")).toHaveFocus();
    await user.click(button("Regenerate key"));
    await waitFor(() => expect(answers).toEqual([true]));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(opener).toHaveFocus());
  });

  it.each([
    ["Cancel", (user: UserEvent) => user.click(button("Cancel"))],
    ["Escape", (user: UserEvent) => user.keyboard("{Escape}")],
    ["an outside click", (user: UserEvent) => user.click(outside())],
  ])("resolves false on %s", async (_path, close) => {
    const { user, opener, answers } = setup(STANDARD);
    await ask(user, opener, STANDARD.title);
    await close(user);
    await waitFor(() => expect(answers).toEqual([false]));
  });

  it("ignores an answer that comes straight after the request shows", async () => {
    const { user, opener, answers } = setup(STANDARD);
    await user.click(opener);
    await screen.findByRole("alertdialog", { name: STANDARD.title });
    vi.setSystemTime(Date.now() + 399);
    await user.click(button("Cancel"));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    vi.setSystemTime(Date.now() + 1);
    await user.click(button("Cancel"));
    await waitFor(() => expect(answers).toEqual([false]));
  });

  it("states the consequence, starts on Cancel and ignores an outside click when destructive", async () => {
    const { user, opener } = setup(DESTRUCTIVE);
    const dialog = await ask(user, opener, DESTRUCTIVE.title);
    expect(dialog).toHaveAccessibleDescription(
      "The endpoint stops responding immediately. This cannot be undone.",
    );
    expect(button("Cancel")).toHaveFocus();
    await user.click(outside());
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });

  it("offers only Close and the link when blocked, and the link resolves false", async () => {
    const onSelect = vi.fn();
    const { user, opener, answers } = setup(blocked(onSelect));
    await ask(user, opener, "Invoice Vendor Lookup cannot be deleted");
    const footer = button("Open project").parentElement;
    expect(footer?.querySelectorAll("button")).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Close" })[1]).toHaveFocus();
    await user.click(button("Open project"));
    await waitFor(() => expect(answers).toEqual([false]));
    expect(onSelect).toHaveBeenCalledOnce();
  });

  it("ignores the link straight after a blocked request shows", async () => {
    const onSelect = vi.fn();
    const { user, opener } = setup(blocked(onSelect));
    await user.click(opener);
    await screen.findByRole("alertdialog");
    await user.click(button("Open project"));
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });

  it("stays busy while the action runs, then resolves true", async () => {
    let finish: () => void = () => undefined;
    const action = () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      });
    const { user, opener, answers } = setup({ ...DESTRUCTIVE, action });
    await ask(user, opener, DESTRUCTIVE.title);
    await user.click(button("Delete deployment"));
    expect(button("Delete deployment")).toHaveAttribute("aria-busy", "true");
    await user.keyboard("{Escape}");
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    finish();
    await waitFor(() => expect(answers).toEqual([true]));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("stays open, logs and shows the error in the dialog when the action fails", async () => {
    const error = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    const action = () => Promise.reject(new Error("409"));
    const { user, opener, answers } = setup({ ...DESTRUCTIVE, action }, SECOND);
    const dialog = await ask(user, opener, DESTRUCTIVE.title);
    await user.click(button("Delete deployment"));
    await waitFor(() => expect(error).toHaveBeenCalledOnce());
    expect(button("Delete deployment")).not.toHaveAttribute("aria-busy");
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      "Something went wrong. Try again.",
    );
    await user.click(button("Cancel"));
    await waitFor(() => expect(answers).toEqual([false]));
    await shown(SECOND.title);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("takes another confirm() while a failed one is still on screen", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const action = () => Promise.reject(new Error("409"));
    const { user, opener, answers } = setup({ ...DESTRUCTIVE, action });
    const dialog = await ask(user, opener, DESTRUCTIVE.title);
    await user.click(button("Delete deployment"));
    await within(dialog).findByRole("alert");
    act(() => void confirm(SECOND).then((ok) => answers.push(ok)));
    await user.click(button("Cancel"));
    await shown(SECOND.title);
    await user.click(button("Regenerate key"));
    await waitFor(() => expect(answers).toEqual([false, true]));
  });

  it("shows nothing for an error describeError leaves out, and can run again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { user, fail, finish, answers } = setupRunning({
      describeError: () => null,
    });
    const dialog = await ask(user, button("Ask"), DESTRUCTIVE.title);
    await user.click(button("Delete deployment"));
    await fail(new Error("cancelled"));
    expect(within(dialog).queryByRole("alert")).toBeNull();
    expect(button("Delete deployment")).not.toHaveAttribute("aria-busy");
    await user.click(button("Delete deployment"));
    await finish();
    expect(answers).toEqual([true]);
  });

  it.each([
    ["the page unmounts", "unmount"],
    ["the scope changes", "move"],
  ] as const)("answers true when the action succeeds after %s", async (_when, leave) => {
    const host = setupRunning();
    await ask(host.user, button("Ask"), DESTRUCTIVE.title);
    await host.user.click(button("Delete deployment"));
    host[leave]("/2");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(host.answers).toEqual([]);
    await host.finish();
    expect(host.answers).toEqual([true]);
  });

  it.each([
    ["the page unmounts", "unmount"],
    ["the scope changes", "move"],
  ] as const)("answers false with a toast when the action fails after %s", async (_when, leave) => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const toasts = spyOnToasts();
    const host = setupRunning({
      describeError: () => ({
        title: "It is in use.",
        requestId: "req-9",
        persistent: true,
      }),
    });
    await ask(host.user, button("Ask"), DESTRUCTIVE.title);
    await host.user.click(button("Delete deployment"));
    host[leave]("/2");
    await host.fail(new Error("409"));
    expect(host.answers).toEqual([false]);
    expect(toasts.mock.calls).toEqual([
      [
        {
          kind: "error",
          title: "It is in use.",
          description: DESTRUCTIVE.title,
          requestId: "req-9",
          persistent: true,
        },
      ],
    ]);
  });

  it("shows no toast for a late failure describeError leaves out", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const toasts = spyOnToasts();
    const host = setupRunning({ describeError: () => null });
    await ask(host.user, button("Ask"), DESTRUCTIVE.title);
    await host.user.click(button("Delete deployment"));
    host.unmount();
    await host.fail(new Error("cancelled"));
    expect(host.answers).toEqual([false]);
    expect(toasts).not.toHaveBeenCalled();
  });

  it("closes a confirm that waits for an answer when the scope changes, answered false", async () => {
    const { user, move, answers } = setupRunning();
    const opener = button("Ask");
    await ask(user, opener, DESTRUCTIVE.title);
    move("/1");
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    move("/2");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(answers).toEqual([false]));
    await waitFor(() => expect(opener).toHaveFocus());
    // And back: one asked on the second scope closes too.
    await ask(user, opener, DESTRUCTIVE.title);
    move("/1");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(answers).toEqual([false, false]));
  });

  it("closes every queued confirm when the scope changes", async () => {
    const { user, move, answers } = setupRunning();
    await ask(user, button("Ask"), DESTRUCTIVE.title);
    act(() => void confirm(SECOND).then((ok) => answers.push(ok)));
    move("/2");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(answers).toEqual([false, false]));
  });

  // A page and its host, replaced together as the app replaces them on a move.
  const page = (key: string, content: ReactNode = null, scope = `/${key}`) => (
    <Fragment key={key}>
      {content}
      <ConfirmHost scope={scope} />
    </Fragment>
  );

  it("shows a confirm asked in the same tick as a move to another page", async () => {
    const answers: boolean[] = [];
    const { rerender } = renderV1(page("1"));
    act(() => {
      rerender(page("2"));
      void confirm(STANDARD).then((ok) => answers.push(ok));
    });
    await shown(STANDARD.title);
    await act(() => new Promise((resolve) => setTimeout(resolve, 5)));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(answers).toEqual([]);
  });

  it("shows a confirm the next page asks in a layout effect", async () => {
    function Asks() {
      useLayoutEffect(() => void confirm(STANDARD), []);
      return null;
    }
    const { rerender } = renderV1(page("1"));
    rerender(page("2", <Asks />));
    await shown(STANDARD.title);
    await act(() => new Promise((resolve) => setTimeout(resolve, 5)));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });

  it.each([
    ["the next page", "/2"],
    ["a page that replaces it at the same path", "/1"],
  ])("never renders a request on %s, which keeps its own focus", async (_page, scope) => {
    let next = false;
    const renders: boolean[] = [];
    function Details() {
      renders.push(next);
      return null;
    }
    function Heading() {
      const ref = useRef<HTMLHeadingElement>(null);
      useEffect(() => ref.current?.focus(), []);
      return (
        <h1 ref={ref} tabIndex={-1}>
          Next
        </h1>
      );
    }
    const { rerender } = renderV1(page("1"));
    act(() => void confirm({ ...STANDARD, details: <Details /> }));
    await shown(STANDARD.title);
    next = true;
    rerender(page("2", <Heading />, scope));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await act(() => new Promise((resolve) => setTimeout(resolve, 5)));
    expect(renders).not.toContain(true);
    expect(screen.getByRole("heading", { name: "Next" })).toHaveFocus();
  });

  it.each([
    ["before its host mounts", null],
    ["in the page's first layout effect", useLayoutEffect],
    ["in the page's first effect", useEffect],
  ])("keeps a confirm asked %s under StrictMode, which repeats the mount", async (_when, useHook) => {
    const answers: boolean[] = [];
    let mounts = 0;
    const asks = () => void confirm(STANDARD).then((ok) => answers.push(ok));
    function Page() {
      useHook?.(asks, []);
      useEffect(() => {
        mounts += 1;
      }, []);
      return null;
    }
    if (!useHook) {
      asks();
    }
    // At the root, as in the app: React repeats effects only there.
    render(page("1", <Page />), { reactStrictMode: true });
    expect(mounts).toBe(2);
    await shown(STANDARD.title);
    await act(() => new Promise((resolve) => setTimeout(resolve, 5)));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(answers).toEqual([]);
  });

  it("closes a confirm when its page leaves under StrictMode", async () => {
    const { rerender } = render(page("1"), { reactStrictMode: true });
    const answers: boolean[] = [];
    act(() => void confirm(STANDARD).then((ok) => answers.push(ok)));
    await shown(STANDARD.title);
    rerender(page("2"));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(answers).toEqual([false]));
  });

  it("shows a confirm the page asks in its first effect", async () => {
    function Page() {
      useEffect(() => void confirm(STANDARD), []);
      return null;
    }
    renderV1(
      <>
        <Page />
        <ConfirmHost scope="/1" />
      </>,
    );
    await shown(STANDARD.title);
  });

  it.each([
    ["succeeds", "finish", true],
    ["fails", "fail", false],
  ] as const)("stays busy for its own action when one left behind %s", async (_how, end, answer) => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const toasts = spyOnToasts();
    const { user, move, answers, ...settle } = setupRunning();
    await ask(user, button("Ask"), DESTRUCTIVE.title);
    await user.click(button("Delete deployment"));
    move("/2");
    let done: () => void = () => undefined;
    const action = () =>
      new Promise<void>((resolve) => {
        done = resolve;
      });
    act(() => void confirm({ ...STANDARD, action }));
    await shown(STANDARD.title);
    await user.click(button("Regenerate key"));
    await settle[end](new Error("409"));
    expect(answers).toEqual([answer]);
    expect(toasts).toHaveBeenCalledTimes(answer ? 0 : 1);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(button("Regenerate key")).toHaveAttribute("aria-busy", "true");
    await act(async () => done());
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("words the error with describeError and clears it when the action runs again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    let calls = 0;
    const action = () => {
      calls += 1;
      return calls === 1
        ? Promise.reject(new Error("409"))
        : new Promise<void>(() => undefined);
    };
    const describeError = (error: unknown) => ({
      title: `Not deleted: ${(error as Error).message}`,
      requestId: "req-9",
    });
    const { user } = renderV1(
      <>
        <Button onClick={() => void confirm({ ...DESTRUCTIVE, action })}>
          Ask
        </Button>
        <ConfirmHost describeError={describeError} />
      </>,
      OUTSIDE,
    );
    const dialog = await ask(user, button("Ask"), DESTRUCTIVE.title);
    await user.click(button("Delete deployment"));
    const alert = await within(dialog).findByRole("alert");
    expect(alert).toHaveTextContent("Not deleted: 409Request ID req-9");
    // Outside the scrolling body, so it is in view wherever the body is scrolled.
    expect(alert.closest("[data-slot=dialog-body]")).toBeNull();
    await user.click(button("Delete deployment"));
    expect(button("Delete deployment")).toHaveAttribute("aria-busy", "true");
    expect(within(dialog).queryByRole("alert")).toBeNull();
  });

  it("refuses a confirm() asked from inside an action, so the dialog cannot lock", async () => {
    const error = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);
    const inner: boolean[] = [];
    const action = async () => {
      inner.push(await confirm(blocked(vi.fn())));
    };
    const { user, opener, answers } = setup({ ...DESTRUCTIVE, action });
    await ask(user, opener, DESTRUCTIVE.title);
    await user.click(button("Delete deployment"));
    await waitFor(() => expect(answers).toEqual([true]));
    expect(inner).toEqual([false]);
    expect(error).toHaveBeenCalledWith(
      "[v1 confirm] called while an action runs: %s",
      "Invoice Vendor Lookup cannot be deleted",
    );
  });

  it("shows a queued request next, focuses its default button, then returns focus", async () => {
    const { user, opener, answers } = setup(STANDARD, DESTRUCTIVE);
    await ask(user, opener, STANDARD.title);
    await user.click(button("Regenerate key"));
    await shown(DESTRUCTIVE.title);
    await waitFor(() => expect(button("Cancel")).toHaveFocus());
    await user.click(button("Cancel"));
    await waitFor(() => expect(answers).toEqual([true, false]));
    await waitFor(() => expect(opener).toHaveFocus());
  });

  it.each([
    ["standard", STANDARD, SECOND, "Regenerate key"],
    [
      "destructive",
      DESTRUCTIVE,
      { ...DESTRUCTIVE, title: "Delete “ETL API”?" },
      "Cancel",
    ],
  ] as const)("starts a queued %s confirm afresh: its own default button takes focus", async (_tone, first, second, target) => {
    const { user, opener } = setup(first, second);
    await ask(user, opener, first.title);
    const body = document.querySelector("[data-slot=dialog-body]");
    const before = button(target);
    const focused: EventTarget[] = [];
    const track = ({ target: node }: FocusEvent) => node && focused.push(node);
    document.addEventListener("focusin", track);
    onTestFinished(() => document.removeEventListener("focusin", track));
    await user.keyboard("{Enter}");
    await shown(second.title);
    await waitFor(() => expect(button(target)).toHaveFocus());
    expect(button(target)).not.toBe(before);
    expect(focused).toContain(button(target));
    // A new body starts at the top.
    expect(document.querySelector("[data-slot=dialog-body]")).not.toBe(body);
  });

  it("announces a queued request's question, not the first one's", async () => {
    const { user, opener } = setup(STANDARD, SECOND);
    const dialog = await ask(user, opener, STANDARD.title);
    const live = dialog.querySelector("[aria-live=assertive]");
    expect(live).toBeEmptyDOMElement();
    await user.click(button("Regenerate key"));
    await shown(SECOND.title);
    // The same region, so the change of its text is announced.
    expect(live).toHaveTextContent(SECOND.title);
    expect(live).toBeInTheDocument();
  });

  it("announces a queued request again when its title repeats the last one's", async () => {
    const { user, opener } = setup(STANDARD, SECOND, SECOND);
    const dialog = await ask(user, opener, STANDARD.title);
    const live = dialog.querySelector("[aria-live=assertive]");
    await user.click(button("Regenerate key"));
    await shown(SECOND.title);
    const announced = live?.firstChild;
    await user.click(button("Regenerate key"));
    await shown(SECOND.title);
    expect(live).toHaveTextContent(SECOND.title);
    // A live region speaks a new node, not one left as it was.
    expect(live?.firstChild).not.toBe(announced);
  });

  it.each([
    "details",
    "description",
    "consequence",
  ])("shows at once while its %s loads, and can be confirmed only after", async (part) => {
    const late = lateContent();
    const { user, dialog, answers } = await askLate({ [part]: late.node });
    const confirmButton = button("Delete deployment");
    expect(button("Cancel")).toHaveFocus();
    expect(confirmButton).toHaveAttribute("aria-disabled", "true");
    await user.click(confirmButton);
    await user.keyboard("{Enter}");
    expect(answers).toEqual([]);
    await late.load();
    expect(within(dialog).getByText("Loaded")).toBeVisible();
    expect(confirmButton).not.toHaveAttribute("aria-disabled");
    passGuard();
    await user.click(confirmButton);
    await waitFor(() => expect(answers).toEqual([true]));
  });

  it("ignores a confirm straight after its late content shows, not a Cancel", async () => {
    const late = lateContent();
    const { answers, user } = await askLate({ details: late.node }, STANDARD);
    await late.load();
    vi.setSystemTime(Date.now() + ANSWER_GUARD_MS - 1);
    await user.keyboard("{Enter}");
    expect(answers).toEqual([]);
    await user.click(button("Cancel"));
    await waitFor(() => expect(answers).toEqual([false]));
  });

  it.each([
    "details",
    "description",
    "consequence",
  ])("says so when its %s cannot load, and can only be dismissed", async (part) => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const late = lateContent();
    const { user, dialog, answers } = await askLate({ [part]: late.node });
    await late.fail();
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      "This could not be loaded.",
    );
    const confirmButton = button("Delete deployment");
    expect(confirmButton).toHaveAttribute("aria-disabled", "true");
    expect(confirmButton).not.toHaveAttribute("aria-busy");
    passGuard();
    await user.click(confirmButton);
    expect(answers).toEqual([]);
    await user.click(button("Cancel"));
    await waitFor(() => expect(answers).toEqual([false]));
    expect(button("Ask")).toBeInTheDocument();
  });

  it("stays off, keeping focus, when one part fails and another loads", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const text = lateContent();
    const details = lateContent();
    const parts = { description: text.node, details: details.node };
    const { user, answers } = await askLate(parts, STANDARD);
    await text.fail();
    expect(button("Regenerate key")).toHaveAttribute("aria-busy", "true");
    await details.load();
    expect(button("Regenerate key")).toHaveAttribute("aria-disabled", "true");
    expect(button("Regenerate key")).toHaveFocus();
    passGuard();
    await user.keyboard("{Enter}");
    expect(answers).toEqual([]);
  });

  it("keeps the confirm of a page that suspends in place", async () => {
    const late = lateContent();
    let hide: (hidden: boolean) => void = () => undefined;
    function Page() {
      const [hidden, setHidden] = useState(false);
      hide = setHidden;
      return hidden ? late.node : null;
    }
    const answers: boolean[] = [];
    renderV1(
      <Suspense fallback={<p>Loading page</p>}>
        <Page />
        <ConfirmHost />
      </Suspense>,
    );
    act(() => void confirm(STANDARD).then((ok) => answers.push(ok)));
    await shown(STANDARD.title);
    await act(async () => hide(true));
    expect(screen.getByText("Loading page")).toBeInTheDocument();
    expect(answers).toEqual([]);
    await late.load();
    expect(
      screen.getByRole("alertdialog", { name: STANDARD.title }),
    ).toBeVisible();
    expect(answers).toEqual([]);
  });

  it("keeps the focus on a standard confirm's button while its content loads", async () => {
    const late = lateContent();
    const { answers, user } = await askLate({ details: late.node }, STANDARD);
    expect(button("Regenerate key")).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(answers).toEqual([]);
    await late.load();
    expect(button("Regenerate key")).toHaveFocus();
    passGuard();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(answers).toEqual([true]));
  });

  it("waits for all of its content to load", async () => {
    const text = lateContent();
    const details = lateContent();
    await askLate({ description: text.node, details: details.node });
    expect(button("Delete deployment")).toHaveAttribute("aria-disabled");
    await text.load();
    expect(button("Delete deployment")).toHaveAttribute("aria-disabled");
    await details.load();
    expect(button("Delete deployment")).not.toHaveAttribute("aria-disabled");
  });

  it.each([
    ["Cancel", (user: UserEvent) => user.click(button("Cancel"))],
    ["Escape", (user: UserEvent) => user.keyboard("{Escape}")],
  ])("is dismissed by %s while its content loads", async (_path, dismiss) => {
    const { user, answers } = await askLate({ details: lateContent().node });
    await dismiss(user);
    await waitFor(() => expect(answers).toEqual([false]));
  });

  it("lets a request be confirmed though the one before it was still loading", async () => {
    const late = lateContent();
    const { user, answers } = setup(
      { ...DESTRUCTIVE, details: late.node },
      SECOND,
    );
    await ask(user, button("Ask"), DESTRUCTIVE.title);
    await user.click(button("Cancel"));
    await shown(SECOND.title);
    await user.click(button("Regenerate key"));
    await waitFor(() => expect(answers).toEqual([false, true]));
  });

  it("returns focus to the opener after a confirm asked right after another", async () => {
    const answers: boolean[] = [];
    const chain = async () => {
      if (await confirm(STANDARD)) {
        answers.push(await confirm(SECOND));
      }
    };
    const { user } = renderV1(
      <>
        <Button onClick={() => void chain()}>Chain</Button>
        <ConfirmHost />
      </>,
    );
    await ask(user, button("Chain"), STANDARD.title);
    await user.click(button("Regenerate key"));
    await shown(SECOND.title);
    await user.click(button("Cancel"));
    await waitFor(() => expect(answers).toEqual([false]));
    await waitFor(() => expect(button("Chain")).toHaveFocus());
  });

  it("lets a double click on the action answer only the request it started on", async () => {
    const { user, opener, answers } = setup(STANDARD, DESTRUCTIVE);
    await ask(user, opener, STANDARD.title);
    await user.dblClick(button("Regenerate key"));
    await waitFor(() => expect(answers).toEqual([true]));
    expect(
      screen.getByRole("alertdialog", { name: DESTRUCTIVE.title }),
    ).toBeInTheDocument();
  });

  it.each([
    ["Cancel", () => button("Cancel")],
    [
      "the header Close",
      () => screen.getAllByRole("button", { name: "Close" })[0],
    ],
    ["the dim layer", outside],
  ])("lets a double click on %s answer only the request it started on", async (_target, target) => {
    const { user, opener, answers } = setup(STANDARD, SECOND);
    await ask(user, opener, STANDARD.title);
    await user.dblClick(target());
    await waitFor(() => expect(answers).toEqual([false]));
    expect(
      screen.getByRole("alertdialog", { name: SECOND.title }),
    ).toBeInTheDocument();
  });

  // user-event never sets `repeat`, so a dispatched repeat stands in for a held key.
  const held = (target: Element, key: string) => {
    const init = { key, repeat: true, bubbles: true, cancelable: true };
    const event = new KeyboardEvent("keydown", init);
    target.dispatchEvent(event);
    return event.defaultPrevented;
  };

  it("cancels a held Enter, so it cannot answer the next request, but a single Enter answers", async () => {
    const { user, opener, answers } = setup(STANDARD);
    await ask(user, opener, STANDARD.title);
    expect(held(button("Regenerate key"), "Enter")).toBe(true);
    expect(held(button("Regenerate key"), "a")).toBe(false);
    expect(button("Regenerate key")).toHaveFocus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(answers).toEqual([true]));
  });

  it("ignores a held Escape, so it cannot dismiss the next request", async () => {
    const { user, opener, answers } = setup(STANDARD, SECOND);
    await ask(user, opener, STANDARD.title);
    await user.keyboard("{Escape}");
    await shown(SECOND.title);
    held(document.activeElement ?? document.body, "Escape");
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(answers).toEqual([false]);
    expect(
      screen.getByRole("alertdialog", { name: SECOND.title }),
    ).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(answers).toEqual([false, false]));
  });
});
