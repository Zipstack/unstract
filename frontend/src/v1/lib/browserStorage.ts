/*
 * Browser storage cleanup when a session ends, for v1 sign-out and (through
 * `@v1`) v0's logout and expired-session paths.
 *
 * A session must not leave the user's data in the browser (connector OAuth
 * state, the last signed-in user). Everything goes except the UI preferences
 * listed below. One of them is keyed by user id (Human Review's old-version
 * choice, `unstract.v1.oldVersion.<userId>`), so those ids outlive a logout;
 * the entry holds only that choice.
 *
 * Other open tabs are told too: they still show the user's data and hold it
 * in their own sessionStorage, so on a sign-out elsewhere they clear it and
 * sign out themselves.
 */

const SIGNED_OUT = "signed-out";

// A sign-out message older than this is stale. A tab the browser froze runs
// queued messages when it thaws; by then someone may have signed in again,
// and logging out on the old message would end that new session in every tab.
const SIGNED_OUT_MAX_AGE_MS = 10_000;

type SignedOutMessage = { type: typeof SIGNED_OUT; sentAt: number };

function isSignedOutMessage(data: unknown): data is SignedOutMessage {
  if (typeof data !== "object" || data === null) {
    return false;
  }
  const { type, sentAt } = data as Partial<SignedOutMessage>;
  return type === SIGNED_OUT && typeof sentAt === "number";
}

// One channel per document for both sending and listening: a BroadcastChannel
// never receives its own messages, so the tab signing out does not react to
// its own announcement.
let channel: BroadcastChannel | null | undefined;

function sessionChannel(): BroadcastChannel | null {
  if (channel === undefined) {
    channel =
      typeof BroadcastChannel === "undefined"
        ? null
        : new BroadcastChannel("unstract.session");
  }
  return channel;
}

const KEPT_KEYS: ReadonlySet<string> = new Set([
  "selectedProduct",
  "collapsed",
  "sidebarPinned",
  "unstract.v1.theme",
  "unstract.v1.preview",
  "unstract.v1.rail",
  // Enterprise plugins: dismissed-banner flags.
  "aps_onboarding_stepper_dismissed",
  "unstract_welcome_card_dismissed",
]);

// One entry per user who chose the old version on this browser (UN-4271).
const KEPT_PREFIXES: readonly string[] = ["unstract.v1.oldVersion."];

function isKept(key: string): boolean {
  return KEPT_KEYS.has(key) || KEPT_PREFIXES.some((p) => key.startsWith(p));
}

let signingOut = false;

/**
 * Whether this document is leaving for a sign-out. Another navigation would
 * cancel it and leave the user signed in, so a page that redirects by itself
 * asks first. It stays set: a sign-out always leaves the page.
 */
export function isSigningOut(): boolean {
  return signingOut;
}

/** Removes every localStorage key except the preferences above. */
export function clearUserLocalStorage(): void {
  try {
    const storage = window.localStorage;
    // Collect first: removing while iterating by index shifts the indices.
    const keys: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (key !== null) {
        keys.push(key);
      }
    }
    for (const key of keys) {
      if (!isKept(key)) {
        storage.removeItem(key);
      }
    }
  } catch {
    // Storage unavailable (sandboxed document): nothing to clear.
  }
}

/**
 * At sign-out: all of sessionStorage, and localStorage bar the preferences.
 * Tells the other open tabs, which then clear theirs and sign out too.
 */
export function clearBrowserStorage(): void {
  signingOut = true;
  try {
    window.sessionStorage.clear();
  } catch {
    // Storage unavailable (sandboxed document): nothing to clear.
  }
  clearUserLocalStorage();
  try {
    const message: SignedOutMessage = { type: SIGNED_OUT, sentAt: Date.now() };
    sessionChannel()?.postMessage(message);
  } catch {
    // A closed or unsupported channel: other tabs find out on their next
    // request instead.
  }
}

/**
 * When another tab signs out, clears this tab's sessionStorage and calls
 * `signOut` to sign this tab out too. Returns the unsubscribe.
 *
 * It signs out rather than reloads: the message can arrive before the server
 * has ended the session (v0 logs out by navigating to the GET logout, and v1
 * falls back to it when the POST fails), and a reload that wins that race
 * would load the user's data again. Logging out again is harmless, so
 * whichever request reaches the server first ends the session.
 *
 * `isSignedOut` reports that this tab is known to have no session (an
 * anonymous share viewer, `/landing`); such a tab only clears its
 * sessionStorage and stays on its page. An unknown state (a v1 page, which
 * does not load the v0 session) signs out, so no user data is left on screen.
 *
 * A stale message (see SIGNED_OUT_MAX_AGE_MS) still clears sessionStorage and
 * leaves the page, but by reloading: the logout has long finished, so the
 * reload loads whatever session exists now. With none, the tab lands signed
 * out and the ended-session cleanup runs; with someone signed in again, it
 * shows their session and ends nothing.
 *
 * `signOut` comes from services/logout.ts, which owns the backend URL.
 */
export function onSignedOutElsewhere(
  signOut: () => void,
  isSignedOut: () => boolean = () => false,
): () => void {
  const current = sessionChannel();
  if (!current) {
    return () => undefined;
  }
  const onMessage = (event: MessageEvent) => {
    if (!isSignedOutMessage(event.data)) {
      return;
    }
    // Safe even when stale: this tab was frozen, so no newer session can have
    // written to its sessionStorage.
    try {
      window.sessionStorage.clear();
    } catch {
      // Storage unavailable: leaving the page still removes the data on screen.
    }
    if (isSignedOut()) {
      return;
    }
    if (Date.now() - event.data.sentAt > SIGNED_OUT_MAX_AGE_MS) {
      window.location.reload();
      return;
    }
    signOut();
  };
  current.addEventListener("message", onMessage);
  return () => current.removeEventListener("message", onMessage);
}
