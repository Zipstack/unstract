import { Button } from "@v1/components/ui/button";
import { cn } from "@v1/lib/cn";
import type { JSX } from "react";
import {
  type FieldValues,
  type UseFormReturn,
  useFormState,
} from "react-hook-form";

export type SaveBarProps<T extends FieldValues> = Readonly<{
  form: UseFormReturn<T, unknown, FieldValues>;
  /** The saved value, for "Unsaved · was 5". */
  was: string | undefined;
}>;

/**
 * General's unsaved-change bar (frame P03): "No changes", or "Unsaved · was
 * <saved value>" with Discard and Save changes. Save submits the form.
 */
export function SaveBar<T extends FieldValues>({
  form,
  was,
}: SaveBarProps<T>): JSX.Element {
  const { isDirty, isSubmitting, errors } = useFormState({
    control: form.control,
  });
  // A server error clears on the next submit, so only schema errors block Save.
  const invalid = Object.entries(errors).some(
    ([key, error]) => key !== "root" && error?.type !== "server",
  );
  const status = isSubmitting
    ? "Saving"
    : isDirty
      ? `Unsaved · was ${was ?? ""}`.trim()
      : "No changes";
  return (
    <>
      <output
        data-testid="platform-save-status"
        className={cn(
          "ui:text-caption",
          isDirty ? "ui:text-warning" : "ui:text-muted-foreground",
        )}
      >
        {status}
      </output>
      {isDirty ? (
        <Button
          variant="outline"
          size="lg"
          disabled={isSubmitting}
          onClick={() => form.reset()}
        >
          Discard
        </Button>
      ) : null}
      <Button
        type="submit"
        size="lg"
        loading={isSubmitting}
        disabled={!isSubmitting && (!isDirty || invalid)}
      >
        Save changes
      </Button>
    </>
  );
}
