import { Button } from "@v1/components/ui/button";
import { Markdown } from "@v1/components/ui/code";
import {
  HELPER_TEXT_CLASS,
  Input,
  isComposing,
  joinIds,
  useFieldControl,
} from "@v1/components/ui/form";
import { Chip } from "@v1/components/ui/select";
import { Checkbox } from "@v1/components/ui/toggles";
import { cn } from "@v1/lib/cn";
import cronstrue from "cronstrue";
import { type JSX, useId, useState } from "react";
import type { FieldOption } from "./types";

type ControlBase = Readonly<{
  disabled?: boolean;
  readOnly?: boolean;
  invalid?: boolean;
  "aria-describedby"?: string;
  "aria-required"?: boolean;
}>;

/** A field's description, which the schemas write in Markdown (links, code, lists). */
export function Description({
  id,
  children,
}: Readonly<{ id: string; children: string }>): JSX.Element {
  return (
    <div id={id} data-slot="schema-form-description">
      <Markdown
        className={cn(HELPER_TEXT_CLASS, "ui:[&_p]:my-0 ui:[&_ul]:my-1")}
      >
        {children}
      </Markdown>
    </div>
  );
}

/** Each item with a key that stays put when another item is removed: a repeat counts its earlier copies. */
function keyed(items: readonly string[]) {
  const seen = new Map<string, number>();
  return items.map((item, index) => {
    const copy = seen.get(item) ?? 0;
    seen.set(item, copy + 1);
    return { item, index, key: `${item}#${copy}` };
  });
}

/** Free-text list items as chips; Enter adds the typed item, Backspace in an empty box removes the last. */
export function TagsInput({
  value,
  onValue,
  placeholder,
  unique,
  ...base
}: ControlBase &
  Readonly<{
    value: readonly string[];
    onValue: (value: string[]) => void;
    placeholder?: string;
    unique: boolean;
  }>): JSX.Element {
  const [draft, setDraft] = useState("");
  const control = useFieldControl(base);
  const add = () => {
    const item = draft.trim();
    if (item === "" || (unique && value.includes(item))) {
      setDraft("");
      return;
    }
    onValue([...value, item]);
    setDraft("");
  };
  const locked = control.disabled || control.readOnly;
  return (
    <div className="ui:grid ui:gap-2">
      {value.length > 0 && (
        <ul className="ui:flex ui:flex-wrap ui:gap-1.5" aria-label="Items">
          {keyed(value).map(({ item, index, key }) => (
            <li key={key}>
              <Chip
                label={item}
                disabled={locked}
                onRemove={
                  locked
                    ? undefined
                    : () => onValue(value.filter((_, i) => i !== index))
                }
              />
            </li>
          ))}
        </ul>
      )}
      <Input
        value={draft}
        disabled={base.disabled}
        readOnly={base.readOnly}
        invalid={base.invalid}
        aria-describedby={base["aria-describedby"]}
        aria-required={base["aria-required"]}
        placeholder={placeholder ?? "Type an item and press Enter"}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={add}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !isComposing(event)) {
            event.preventDefault();
            add();
          } else if (
            event.key === "Backspace" &&
            !event.repeat &&
            draft === "" &&
            value.length > 0 &&
            !locked
          ) {
            onValue(value.slice(0, -1));
          }
        }}
      />
    </div>
  );
}

/** Several choices from a short list, one checkbox each. */
export function CheckboxGroup({
  options,
  value,
  onValue,
  ...base
}: ControlBase &
  Readonly<{
    options: readonly FieldOption[];
    value: readonly unknown[];
    onValue: (value: unknown[]) => void;
  }>): JSX.Element {
  const control = useFieldControl(base);
  return (
    <fieldset
      id={control.id}
      aria-labelledby={control.labelId}
      aria-describedby={control["aria-describedby"]}
      aria-invalid={control["aria-invalid"]}
      className="ui:grid ui:gap-2"
    >
      {options.map((option) => (
        <Checkbox
          key={option.value}
          label={option.label}
          checked={value.includes(option.raw)}
          disabled={control.disabled || control.readOnly}
          onCheckedChange={(checked) =>
            onValue(
              checked === true
                ? [...value, option.raw]
                : value.filter((v) => v !== option.raw),
            )
          }
        />
      ))}
    </fieldset>
  );
}

const pad = (n: number) => String(n).padStart(2, "0");

/** An ISO date-time as the local `YYYY-MM-DDTHH:mm` a datetime-local input shows. */
export function toLocalInput(iso: unknown): string {
  if (typeof iso !== "string" || iso === "") {
    return "";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  const year = String(date.getFullYear()).padStart(4, "0");
  return `${year}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** A local date-time input backed by an ISO string. */
export function DateTimeInput({
  value,
  onValue,
  ...base
}: ControlBase &
  Readonly<{
    value: unknown;
    onValue: (value: string) => void;
  }>): JSX.Element {
  return (
    <Input
      type="datetime-local"
      {...base}
      value={toLocalInput(value)}
      onChange={(event) =>
        onValue(
          event.target.value === ""
            ? ""
            : new Date(event.target.value).toISOString(),
        )
      }
    />
  );
}

/** What a cron expression means, in words; null when it does not parse. */
export function describeCron(value: string): string | null {
  try {
    return cronstrue.toString(value, { throwExceptionOnParseError: true });
  } catch {
    return null;
  }
}

/** A cron schedule, with what it means in words under it. */
export function ScheduleInput({
  value,
  onValue,
  placeholder,
  ...base
}: ControlBase &
  Readonly<{
    value: string;
    onValue: (value: string) => void;
    placeholder?: string;
  }>): JSX.Element {
  const meaningId = useId();
  const meaning = value.trim() === "" ? null : describeCron(value);
  return (
    <div className="ui:grid ui:gap-1.5">
      <Input
        {...base}
        aria-describedby={joinIds(
          meaning ? meaningId : undefined,
          base["aria-describedby"],
        )}
        value={value}
        placeholder={placeholder ?? "0 9 * * 1-5"}
        spellCheck={false}
        onChange={(event) => onValue(event.target.value)}
      />
      {meaning && (
        <p id={meaningId} className={HELPER_TEXT_CLASS}>
          Runs {meaning.charAt(0).toLowerCase()}
          {meaning.slice(1)}.
        </p>
      )}
    </div>
  );
}

export type OAuthButtonProps = Readonly<{
  /** The provider's name, as "Sign in with {provider}" shows it. */
  provider: string;
  onSignIn: () => void;
  /** The sign-in window is open. */
  pending?: boolean;
  /** An account is stored or was just signed in. */
  signedIn?: boolean;
  disabled?: boolean;
}>;

/** Signs in with the connector's provider; the sign-in flow is the caller's. */
export function OAuthButton({
  provider,
  onSignIn,
  pending,
  signedIn,
  disabled,
}: OAuthButtonProps): JSX.Element {
  return (
    <div className="ui:flex ui:items-center ui:justify-between ui:gap-4 ui:rounded-lg ui:border ui:border-border ui:px-4 ui:py-3">
      <p className="ui:text-body-small ui:text-muted-foreground">
        {signedIn
          ? `Signed in with ${provider}. Sign in again to change the account.`
          : `This connector signs in with ${provider}. A window opens for it.`}
      </p>
      <Button
        type="button"
        variant={signedIn ? "outline" : "primary"}
        loading={pending}
        disabled={disabled}
        onClick={onSignIn}
      >
        Sign in with {provider}
      </Button>
    </div>
  );
}
