import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

/** Text that must render: no null, undefined or boolean. */
type Text = Exclude<ReactNode, null | undefined | boolean>;

type ConfirmBase = Readonly<{
  /** The question; it names the dialog. */
  title: string;
  /** A panel under the text, e.g. the items affected. */
  details?: ReactNode;
  /** The glyph in the header chip. */
  icon?: LucideIcon;
}>;

type ConfirmAction = Readonly<{
  /** What happens, under the title; it describes the dialog. */
  description: Text;
  /** The action button's label, a verb: "Delete deployment". */
  confirmLabel: string;
  confirmIcon?: LucideIcon;
  /** Default "Cancel". */
  cancelLabel?: string;
  /** Runs while the dialog shows busy; a throw keeps the dialog open. */
  action?: () => Promise<void>;
}>;

// Another tone's fields must not compile, even in options built into a variable first.
type Without<K extends PropertyKey> = Readonly<{ [P in K]?: never }>;
type WithoutBlocked = Without<"reason" | "link" | "closeLabel">;

export type StandardConfirm = ConfirmBase &
  ConfirmAction &
  WithoutBlocked &
  Without<"consequence"> &
  Readonly<{ tone?: "standard" }>;

export type DestructiveConfirm = ConfirmBase &
  ConfirmAction &
  WithoutBlocked &
  Readonly<{
    tone: "destructive";
    /** The red note, e.g. "This cannot be undone." */
    consequence: Text;
  }>;

export type BlockedConfirm = ConfirmBase &
  Without<keyof ConfirmAction | "consequence"> &
  Readonly<{
    tone: "blocked";
    /** Why it cannot proceed, and what to do first. */
    reason: Text;
    /** A way to fix it, e.g. "Open project"; it closes the dialog. */
    link?: Readonly<{ label: string; onSelect: () => void }>;
    /** Default "Close". */
    closeLabel?: string;
  }>;

export type ConfirmOptions =
  | StandardConfirm
  | DestructiveConfirm
  | BlockedConfirm;

export type ConfirmRequest = Readonly<{
  id: number;
  options: ConfirmOptions;
  /** The host and scope it belongs to; unset until a commit has seen it. */
  owner?: string;
}>;

type Pending = ConfirmRequest & {
  readonly resolve: (ok: boolean) => void;
  owner?: string;
};

let queue: readonly Pending[] = [];
let listener: (() => void) | null = null;
// Requests whose action runs; one that leaves the screen is still answered when it settles.
const running = new Map<number, Pending>();
// Taken out of the queue when their owner left, not answered yet.
let left: readonly Pending[] = [];
let nextId = 1;

function setQueue(next: readonly Pending[]): void {
  queue = next;
  listener?.();
}

/** Marks the request on screen, `id`, as running its `action`, or request `id` as ended. */
export function setConfirmRunning(id: number, value: boolean): void {
  const head = queue[0];
  if (!value) {
    running.delete(id);
  } else if (head?.id === id) {
    running.set(id, head);
  }
}

// Answers false, with a warning if no host saw it; a request whose action runs waits for it to settle.
function answerFalse(dropped: readonly Pending[]): void {
  for (const { id, options, owner, resolve } of dropped) {
    if (owner === undefined) {
      console.warn("[v1 confirm] no ConfirmHost mounted: %s", options.title);
    }
    if (!running.has(id)) {
      resolve(false);
    }
  }
}

/** Gives the requests no commit has seen to `owner`, and back those it left in this task. */
export function claimConfirms(owner: string): void {
  const back = left.filter((entry) => entry.owner === owner);
  if (back.length > 0) {
    left = left.filter((entry) => entry.owner !== owner);
    setQueue([...back, ...queue]);
  }
  for (const entry of queue) {
    entry.owner ??= owner;
  }
}

/** Drops the requests of `owner`, which left the screen; StrictMode's repeated mount claims them back first. */
export function dropConfirms(owner: string): void {
  const gone = queue.filter((entry) => entry.owner === owner);
  if (gone.length === 0) {
    return;
  }
  setQueue(queue.filter((entry) => entry.owner !== owner));
  left = [...left, ...gone];
  queueMicrotask(() => {
    const unclaimed = gone.filter((entry) => left.includes(entry));
    left = left.filter((entry) => !unclaimed.includes(entry));
    answerFalse(unclaimed);
  });
}

// A host that mounts in the same commit as the caller subscribes after its effects.
function dropIfNoHost(): void {
  if (!listener) {
    const dropped = queue;
    setQueue([]);
    answerFalse(dropped);
  }
}

/**
 * Resolves true when the user confirms; any other close, and every blocked
 * request, resolves false. With no host by the next task it resolves false
 * and warns. Once an `action` runs, the answer is whether it succeeded.
 */
export function confirm(options: ConfirmOptions): Promise<boolean> {
  // Only while the request on screen is running, not one that has left it.
  if (queue[0] && running.has(queue[0].id)) {
    console.error(
      "[v1 confirm] called while an action runs: %s",
      options.title,
    );
    return Promise.resolve(false);
  }
  return new Promise((resolve) => {
    setQueue([...queue, { id: nextId++, options, resolve }]);
    if (!listener) {
      setTimeout(dropIfNoHost, 0);
    }
  });
}

/** Every open request; the first is on screen. */
export function openConfirms(): readonly ConfirmRequest[] {
  return queue;
}

/** The request on screen, or null. */
export function currentConfirm(): ConfirmRequest | null {
  return queue[0] ?? null;
}

/** Answers request `id`, on screen or still running, and shows the next; a blocked one is always false. */
export function settleConfirm(id: number, ok: boolean): void {
  const head = queue[0];
  const entry = head?.id === id ? head : running.get(id);
  entry?.resolve(ok && entry.options.tone !== "blocked");
  if (entry && entry === head) {
    setQueue(queue.slice(1));
  }
}

/** The host's subscription; with no other host by the next task, the queue is dropped. */
export function subscribeConfirm(onChange: () => void): () => void {
  listener = onChange;
  return () => {
    if (listener !== onChange) {
      return;
    }
    listener = null;
    // The next page's host may subscribe in this commit, and its page may have asked already.
    setTimeout(dropIfNoHost, 0);
  };
}
