import type { PdfDocumentState } from "@v1/hooks/usePdfDocument";
import { MAX_FILE_BYTES, MAX_UNPACKED_BYTES } from "@v1/lib/spreadsheet/limits";
import type { SpreadsheetFailure } from "@v1/lib/spreadsheet/types";
import { type FormEvent, useEffect, useId, useRef, useState } from "react";

/**
 * Every document state except `ready`, which the content renders instead, and
 * `no-text`: a text source that was read and holds nothing.
 */
export type ViewerStatusState =
  | Exclude<PdfDocumentState, { status: "ready" }>
  | { status: "no-text" }
  | { status: "sheet-failed"; failure: SpreadsheetFailure };

export interface ViewerStatusProps {
  state: ViewerStatusState;
  onRetry: () => void;
  onSubmitPassword: (password: string) => void;
}

const panel =
  "ui:flex ui:h-full ui:min-h-48 ui:flex-col ui:items-center ui:justify-center ui:gap-3 ui:p-6 ui:text-center ui:text-body ui:text-muted-foreground";
const title = "ui:text-section-title ui:text-foreground";
const button =
  "ui:inline-flex ui:items-center ui:justify-center ui:rounded-md ui:bg-primary ui:px-4 ui:py-2 ui:text-body ui:text-primary-foreground ui:focus-visible:focus-ring";

/** What the viewer shows while a document loads, fails, or needs a password. */
export function ViewerStatus({
  state,
  onRetry,
  onSubmitPassword,
}: ViewerStatusProps) {
  switch (state.status) {
    case "loading":
      return (
        <output className={panel} aria-live="polite">
          Loading document…
        </output>
      );
    case "empty":
      return (
        <div className={panel}>
          <p className={title}>No document</p>
          <p>There is nothing to show yet.</p>
        </div>
      );
    case "no-text":
      return (
        <div className={panel}>
          <p className={title}>No text found</p>
          <p>The document was read, but no text came out of it.</p>
        </div>
      );
    case "unsupported":
      return (
        <div className={panel} role="alert">
          <p className={title}>This file can't be previewed</p>
          <p>It isn't a PDF, or the PDF is damaged.</p>
        </div>
      );
    case "failed":
      return (
        <div className={panel} role="alert">
          <p className={title}>The document didn't load</p>
          <p>{state.message}</p>
          <button type="button" className={button} onClick={onRetry}>
            Retry
          </button>
        </div>
      );
    case "sheet-failed":
      return <SheetFailure failure={state.failure} onRetry={onRetry} />;
    case "password":
      return (
        <PasswordPrompt
          incorrect={state.incorrect}
          onSubmit={onSubmitPassword}
        />
      );
  }
}

const megabytes = (bytes: number): string => `${bytes / (1024 * 1024)} MB`;

/** Why a spreadsheet can't be shown; a retry only where one could help. */
function SheetFailure({
  failure,
  onRetry,
}: {
  failure: SpreadsheetFailure;
  onRetry: () => void;
}) {
  let heading: string;
  let detail: string;
  let retry = false;
  switch (failure.kind) {
    case "encrypted":
      heading = "This spreadsheet is password-protected";
      detail = "Password-protected spreadsheets can't be previewed.";
      break;
    case "too-large":
      heading = "This spreadsheet is too large to preview";
      detail =
        failure.limit === "file"
          ? `Files over ${megabytes(MAX_FILE_BYTES)} can't be previewed.`
          : `It unpacks to more than ${megabytes(MAX_UNPACKED_BYTES)}, which is too much to preview.`;
      break;
    case "unsupported":
      heading = "This file can't be previewed";
      detail = "It isn't a spreadsheet the viewer can read, or it is damaged.";
      break;
    case "timeout":
      heading = "The spreadsheet took too long to open";
      detail = "It may be too large or too complex to preview.";
      retry = true;
      break;
    case "stopped":
      heading = "The spreadsheet didn't load";
      detail = "The spreadsheet viewer stopped.";
      retry = true;
      break;
    case "failed":
      heading = "The spreadsheet didn't load";
      detail = failure.message;
      retry = true;
      break;
  }
  return (
    <div className={panel} role="alert">
      <p className={title}>{heading}</p>
      <p>{detail}</p>
      {retry && (
        <button type="button" className={button} onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

function PasswordPrompt({
  incorrect,
  onSubmit,
}: {
  incorrect: boolean;
  onSubmit: (password: string) => void;
}) {
  const [password, setPassword] = useState("");
  const inputId = useId();
  const errorId = useId();
  const inputRef = useRef<HTMLInputElement | null>(null);
  // Submitting swaps this form for the loading state, so the field's focus is
  // lost. When the prompt comes back after a wrong password, give it back, so
  // a keyboard user can retype straight away. Not on first showing: the
  // viewer does not take focus from the page around it unasked.
  useEffect(() => {
    if (incorrect) {
      inputRef.current?.focus();
    }
  }, [incorrect]);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (password !== "") {
      onSubmit(password);
    }
  };
  return (
    <form className={panel} onSubmit={submit}>
      <p className={title}>This document is password-protected</p>
      <label htmlFor={inputId}>Password</label>
      <input
        ref={inputRef}
        id={inputId}
        type="password"
        autoComplete="off"
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        aria-invalid={incorrect}
        aria-describedby={incorrect ? errorId : undefined}
        className="ui:rounded-md ui:border ui:border-input ui:bg-background ui:px-3 ui:py-2 ui:text-body ui:text-foreground ui:focus-visible:focus-ring"
      />
      {incorrect && (
        <p id={errorId} role="alert" className="ui:text-destructive">
          That password is incorrect.
        </p>
      )}
      <button type="submit" className={button}>
        Open
      </button>
    </form>
  );
}
