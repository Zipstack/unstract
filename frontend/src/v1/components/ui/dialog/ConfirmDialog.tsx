import { Button } from "@v1/components/ui/button";
import { InlineCode } from "@v1/components/ui/code";
import { cn } from "@v1/lib/cn";
import { STATUS_ICONS } from "@v1/lib/icons";
import type { LucideIcon } from "lucide-react";
import { Dialog as RadixDialog } from "radix-ui";
import {
  type JSX,
  type ReactNode,
  Suspense,
  useLayoutEffect,
  useReducer,
  useState,
} from "react";
import type {
  BlockedConfirm,
  ConfirmOptions,
  DestructiveConfirm,
  StandardConfirm,
} from "./confirm";
import {
  Dialog,
  DialogBody,
  DialogCancel,
  DialogContent,
  DialogFooter,
  DialogHeader,
  PinnedAlert,
} from "./Dialog";

type Tone = NonNullable<ConfirmOptions["tone"]>;

const CHIP_CLASS: Readonly<Record<Tone, string>> = {
  standard: "ui:bg-warning/10 ui:text-warning",
  destructive: "ui:bg-destructive/10 ui:text-destructive",
  blocked: "ui:bg-warning/10 ui:text-warning",
};

function IconChip({ icon: Icon, tone }: { icon: LucideIcon; tone: Tone }) {
  return (
    <div
      className={cn(
        "ui:flex ui:size-8 ui:items-center ui:justify-center ui:rounded-lg",
        CHIP_CLASS[tone],
      )}
    >
      <Icon aria-hidden className="ui:size-4" />
    </div>
  );
}

type Wait = (change: 1 | -1) => void;

// Stands in for content that still loads, and counts as one wait while it does.
function Waiting({ wait }: { wait: Wait }) {
  useLayoutEffect(() => {
    wait(1);
    return () => wait(-1);
  }, [wait]);
  return null;
}

// How much content still loads; nothing is confirmed before all of it has been shown.
const useWaits = () =>
  useReducer((sum: number, change: 1 | -1) => sum + change, 0);

// Without a boundary, content that suspends hides the page, and the host with it.
function Late({ wait, children }: { wait: Wait; children: ReactNode }) {
  return <Suspense fallback={<Waiting wait={wait} />}>{children}</Suspense>;
}

const ConsequenceIcon = STATUS_ICONS.warning;

/** The text that describes the dialog: what happens, or why it cannot. */
function ConfirmText({
  options,
  wait,
}: {
  options: ConfirmOptions;
  wait: Wait;
}) {
  const blocked = options.tone === "blocked";
  const consequence =
    options.tone === "destructive" ? options.consequence : null;
  return (
    <RadixDialog.Description asChild>
      <div className="ui:flex ui:flex-col ui:gap-3">
        <Late wait={wait}>
          <div>{blocked ? options.reason : options.description}</div>
          {consequence ? (
            <div className="ui:flex ui:items-start ui:gap-2 ui:rounded-md ui:border ui:border-destructive/25 ui:bg-destructive/10 ui:px-3 ui:py-2 ui:text-body-small ui:text-destructive">
              <ConsequenceIcon aria-hidden className="ui:mt-0.5 ui:size-4" />
              <div>{consequence}</div>
            </div>
          ) : null}
        </Late>
      </div>
    </RadixDialog.Description>
  );
}

// The panel under the text, e.g. the items a delete affects; it may load after the text.
function Details({ wait, children }: { wait: Wait; children?: ReactNode }) {
  return children ? (
    <Late wait={wait}>
      <div className="ui:rounded-lg ui:bg-muted ui:px-4 ui:py-3 ui:text-body-small">
        {children}
      </div>
    </Late>
  ) : null;
}

/** Why the last action failed, and the failed request's id for support. */
export type ConfirmError = Readonly<{
  title: string;
  requestId?: string;
  /** Shown as a toast, it stays until dismissed. */
  persistent?: boolean;
}>;

function FailureAlert({ error }: { error?: ConfirmError }) {
  return error ? (
    <PinnedAlert title={error.title}>
      {error.requestId ? (
        <>
          Request ID <InlineCode variant="plain">{error.requestId}</InlineCode>
        </>
      ) : null}
    </PinnedAlert>
  ) : null;
}

type HeldKey = Readonly<{
  key: string;
  repeat: boolean;
  preventDefault: () => void;
}>;

// A held Enter or Escape repeats; only its first press may answer.
function ignoreHeldKey(event: HeldKey): void {
  if (event.repeat && (event.key === "Enter" || event.key === "Escape")) {
    event.preventDefault();
  }
}

type Answer = Readonly<{
  busy: boolean;
  onConfirm: () => void;
  onDismiss: () => void;
  /** The blocked tone's link; it closes the dialog first. */
  onLink?: () => void;
}>;

// A destructive action is never the default: focus starts on Cancel.
function ConfirmActions({
  options,
  busy,
  waiting,
  onConfirm,
}: Answer & {
  options: StandardConfirm | DestructiveConfirm;
  waiting: boolean;
}) {
  const destructive = options.tone === "destructive";
  return (
    <>
      <DialogCancel data-autofocus={destructive || undefined}>
        {options.cancelLabel ?? "Cancel"}
      </DialogCancel>
      <Button
        size="lg"
        variant={destructive ? "destructive" : "primary"}
        leadingIcon={options.confirmIcon}
        loading={busy || waiting}
        data-autofocus={destructive ? undefined : true}
        onClick={onConfirm}
      >
        {options.confirmLabel}
      </Button>
    </>
  );
}

function BlockedActions({
  options,
  onLink,
}: Pick<Answer, "onLink"> & { options: BlockedConfirm }) {
  return (
    <>
      <DialogCancel data-autofocus>
        {options.closeLabel ?? "Close"}
      </DialogCancel>
      {options.link ? (
        <Button size="lg" onClick={onLink}>
          {options.link.label}
        </Button>
      ) : null}
    </>
  );
}

const iconOf = ({ icon, tone }: ConfirmOptions) =>
  icon ?? (tone === "destructive" ? STATUS_ICONS.warning : undefined);

function ConfirmParts({
  options,
  error,
  ...answer
}: Answer & { options: ConfirmOptions; error?: ConfirmError }) {
  const [waits, wait] = useWaits();
  const tone = options.tone ?? "standard";
  const icon = iconOf(options);
  return (
    <>
      <DialogHeader
        title={options.title}
        titleSize="section"
        leading={icon ? <IconChip icon={icon} tone={tone} /> : undefined}
      />
      <FailureAlert error={error} />
      <DialogBody>
        <ConfirmText options={options} wait={wait} />
        <Details wait={wait}>{options.details}</Details>
      </DialogBody>
      <DialogFooter>
        {options.tone === "blocked" ? (
          <BlockedActions options={options} onLink={answer.onLink} />
        ) : (
          <ConfirmActions options={options} waiting={waits > 0} {...answer} />
        )}
      </DialogFooter>
    </>
  );
}

export type ConfirmDialogProps = Partial<Pick<Answer, "busy">> &
  Omit<Answer, "busy"> &
  Readonly<{
    /** The request on screen; null closes the dialog. */
    options: ConfirmOptions | null;
    /** The request's id; another one gets new nodes, so it starts unscrolled, and is announced. */
    id?: number;
    /** Why the last action failed, shown in the dialog (a modal hides toasts from keyboard users). */
    error?: ConfirmError;
  }>;

// A dialog's name is announced when it opens, so a request that takes its place needs a live region; a new node announces a repeated title.
function SwapNotice({ title, id }: { title?: string; id?: number }) {
  const [openedOn] = useState(id);
  return (
    <p aria-live="assertive" className="ui:sr-only">
      {id === openedOn ? null : <span key={id}>{title}</span>}
    </p>
  );
}

/** A confirm on the dialog shell: an alert dialog; a destructive one ignores outside clicks. */
export function ConfirmDialog({
  options,
  id,
  busy = false,
  ...parts
}: ConfirmDialogProps): JSX.Element {
  return (
    <Dialog
      open={options !== null}
      busy={busy}
      dismissible={options?.tone !== "destructive"}
      onOpenChange={(open) => open || parts.onDismiss()}
    >
      <DialogContent
        size="sm"
        role="alertdialog"
        data-slot="confirm-dialog"
        onKeyDown={ignoreHeldKey}
        onEscapeKeyDown={ignoreHeldKey}
      >
        {options ? (
          <ConfirmParts key={id} {...parts} options={options} busy={busy} />
        ) : null}
        <SwapNotice id={id} title={options?.title} />
      </DialogContent>
    </Dialog>
  );
}
