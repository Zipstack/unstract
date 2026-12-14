import { Chip } from "@v1/components/ui/display";
import {
  FieldFrame,
  fieldControlClass,
  useFieldControl,
} from "@v1/components/ui/form";
import { cn } from "@v1/lib/cn";
import { splitEmails } from "@v1/pages/platform/access/model";
import {
  type ClipboardEvent,
  type JSX,
  type KeyboardEvent,
  useState,
} from "react";

export type EmailListInputProps = Readonly<{
  value: readonly string[];
  onValueChange: (emails: readonly string[]) => void;
  placeholder?: string;
  disabled?: boolean;
  invalid?: boolean;
  id?: string;
  "aria-describedby"?: string;
}>;

const SEPARATOR = /[\s,;]/;

/**
 * Free-text e-mail addresses as chips (frame P07): typed or pasted, split on
 * commas, semicolons, spaces and new lines. Enter, a separator or leaving
 * the field turns the text into chips; Backspace in an empty box removes the
 * last one. Not a picker: the Select family has no free-text entry. Inside a
 * `Field` it takes the Field's label and state.
 */
export function EmailListInput({
  value,
  onValueChange,
  placeholder,
  disabled,
  invalid,
  id,
  "aria-describedby": describedBy,
}: EmailListInputProps): JSX.Element {
  const control = useFieldControl({
    id,
    invalid,
    disabled,
    "aria-describedby": describedBy,
  });
  const [text, setText] = useState("");

  const add = (parts: readonly string[]) => {
    const seen = new Set(value.map((e) => e.toLowerCase()));
    const next = [...value];
    for (const part of parts) {
      if (!seen.has(part.toLowerCase())) {
        seen.add(part.toLowerCase());
        next.push(part);
      }
    }
    if (next.length !== value.length) {
      onValueChange(next);
    }
  };

  const commit = () => {
    add(splitEmails(text));
    setText("");
  };

  const onChange = (raw: string) => {
    if (!SEPARATOR.test(raw)) {
      setText(raw);
      return;
    }
    // Everything up to the last separator is complete; the rest is still being typed.
    const parts = raw.split(SEPARATOR);
    const rest = parts.pop() ?? "";
    add(parts.map((p) => p.trim()).filter(Boolean));
    setText(rest);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      event.preventDefault();
      commit();
    } else if (event.key === "Backspace" && text === "" && value.length > 0) {
      onValueChange(value.slice(0, -1));
    }
  };

  const onPaste = (event: ClipboardEvent<HTMLInputElement>) => {
    const pasted = event.clipboardData.getData("text");
    if (SEPARATOR.test(pasted)) {
      event.preventDefault();
      add(splitEmails(`${text}${pasted}`));
      setText("");
    }
  };

  return (
    <FieldFrame
      multiline
      invalid={control.invalid}
      disabled={control.disabled}
      className="ui:min-h-8 ui:flex-wrap ui:items-center ui:gap-1 ui:px-2 ui:py-1"
    >
      {value.map((email) => (
        <Chip
          key={email}
          label={email}
          disabled={control.disabled}
          onRemove={() => onValueChange(value.filter((e) => e !== email))}
        />
      ))}
      <input
        data-slot="control"
        id={control.id}
        aria-describedby={control["aria-describedby"]}
        aria-invalid={control["aria-invalid"]}
        disabled={control.disabled}
        type="text"
        inputMode="email"
        autoComplete="off"
        value={text}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
        onBlur={commit}
        className={cn(fieldControlClass, "ui:h-6 ui:min-w-40")}
      />
    </FieldFrame>
  );
}
