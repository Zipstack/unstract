// SEAM: replace with P1-T18 (file inputs). Keep the props: the form
// passes a data URL and takes one back, so the swap stays in this file.

import { Button } from "@v1/components/ui/button";
import { useFieldControl } from "@v1/components/ui/form";
import { ACTION_ICONS } from "@v1/lib/icons";
import { toast } from "@v1/lib/notify";
import { type JSX, useRef } from "react";

export type FileInputProps = Readonly<{
  /** The file as a data URL with its name, `data:<type>;name=<name>;base64,…`, as rjsf's `data-url` format holds it. */
  value: string | undefined;
  onValue: (value: string | undefined) => void;
  disabled?: boolean;
  invalid?: boolean;
  "aria-describedby"?: string;
}>;

/** The file name a data URL carries, if any. */
export function fileNameOf(value: string | undefined): string | undefined {
  const match = value?.match(/^data:[^,]*;name=([^;,]+)/);
  return match ? decodeURIComponent(match[1]) : undefined;
}

/** Reads `file` as a data URL with its name added. */
export function readAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () =>
      reject(reader.error ?? new Error(`Could not read ${file.name}`));
    reader.onload = () => {
      const url = typeof reader.result === "string" ? reader.result : "";
      const name = `;name=${encodeURIComponent(file.name)}`;
      resolve(url.replace(/;base64,/, `${name};base64,`));
    };
    reader.readAsDataURL(file);
  });
}

/** One file, picked with a button and kept as a data URL. */
export function FileInput({
  value,
  onValue,
  disabled,
  invalid,
  "aria-describedby": describedBy,
}: FileInputProps): JSX.Element {
  const control = useFieldControl({
    "aria-describedby": describedBy,
    invalid,
    disabled,
  });
  const input = useRef<HTMLInputElement>(null);
  // Each pick or Remove takes a new number; only the latest read may set the value.
  const latestRead = useRef(0);
  const name = fileNameOf(value) ?? (value ? "Chosen file" : undefined);
  return (
    <div className="ui:flex ui:items-center ui:gap-2">
      <Button
        id={control.id}
        type="button"
        variant="outline"
        leadingIcon={ACTION_ICONS.upload}
        disabled={control.disabled}
        aria-describedby={control["aria-describedby"]}
        aria-invalid={control["aria-invalid"]}
        onClick={() => input.current?.click()}
      >
        {name ? "Replace file" : "Choose file"}
      </Button>
      <input
        ref={input}
        type="file"
        hidden
        tabIndex={-1}
        aria-hidden
        disabled={control.disabled}
        data-testid="schema-form-file"
        onChange={async (event) => {
          const file = event.target.files?.[0];
          const input = event.target;
          if (file) {
            latestRead.current += 1;
            const read = latestRead.current;
            try {
              const url = await readAsDataUrl(file);
              if (read === latestRead.current) {
                onValue(url);
              }
            } catch {
              if (read === latestRead.current) {
                toast.error("Could not read the file", {
                  description: "Choose it again, or another file.",
                });
              }
            }
          }
          input.value = "";
        }}
      />
      {name && (
        <>
          <span className="ui:min-w-0 ui:truncate ui:text-body-small">
            {name}
          </span>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={control.disabled}
            aria-label={`Remove ${name}`}
            onClick={() => {
              latestRead.current += 1;
              onValue(undefined);
            }}
          >
            Remove
          </Button>
        </>
      )}
    </div>
  );
}
