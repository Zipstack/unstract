import {
  fieldFrameVariants,
  joinIds,
  useFieldControl,
} from "@v1/components/ui/form";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@v1/components/ui/overlay";
import { cn } from "@v1/lib/cn";
import { formatDay, isDayText, toDate, toDayText } from "@v1/lib/datetime";
import { CalendarDays } from "lucide-react";
import { type JSX, type Ref, useId, useState } from "react";
import { Calendar } from "./Calendar";

export type DatePickerProps = Readonly<{
  /** The day as `2026-08-20`; "" when none is chosen. */
  value: string;
  onValueChange: (value: string) => void;
  /** Lets a click on the chosen day clear it. */
  clearable?: boolean;
  placeholder?: string;
  /** Submits the day with a native form. */
  name?: string;
  disabled?: boolean;
  readOnly?: boolean;
  invalid?: boolean;
  id?: string;
  /** Names the field when no `Field` label does. */
  "aria-label"?: string;
  "aria-describedby"?: string;
  /** Classes for the trigger. */
  className?: string;
  ref?: Ref<HTMLButtonElement>;
  "data-testid"?: string;
}>;

/** One day, picked from a calendar. */
export function DatePicker({
  value,
  onValueChange,
  clearable = false,
  placeholder = "Pick a date",
  name,
  className,
  "aria-label": ariaLabel,
  "data-testid": testId,
  ref,
  ...props
}: DatePickerProps): JSX.Element {
  const control = useFieldControl(props);
  // The label names the button, so its text (the day) is its description.
  const valueId = useId();
  const [open, setOpen] = useState(false);
  const locked = control.disabled || control.readOnly;
  const day = isDayText(value) ? (toDate(value) ?? undefined) : undefined;
  const pick = (next: Date | undefined) => {
    if (next || clearable) {
      onValueChange(next ? toDayText(next) : "");
    }
    setOpen(false);
  };
  return (
    <Popover open={open && !locked} onOpenChange={setOpen}>
      <PopoverTrigger
        ref={ref}
        id={control.id}
        disabled={locked}
        aria-label={ariaLabel}
        aria-describedby={joinIds(valueId, control["aria-describedby"])}
        data-invalid={control.invalid ? "" : undefined}
        data-readonly={control.readOnly ? "" : undefined}
        data-slot="date-picker"
        data-testid={testId}
        className={cn(
          fieldFrameVariants({ focus: "self" }),
          "ui:cursor-pointer ui:text-left ui:disabled:cursor-not-allowed",
          control.disabled && "ui:opacity-50",
          className,
        )}
      >
        <CalendarDays
          aria-hidden
          className="ui:size-4 ui:shrink-0 ui:text-muted-foreground"
        />
        <span
          id={valueId}
          className={cn("ui:truncate", !day && "ui:text-muted-foreground")}
        >
          {day ? formatDay(day) : placeholder}
        </span>
      </PopoverTrigger>
      {name ? <input type="hidden" name={name} value={value} /> : null}
      <PopoverContent
        aria-label={ariaLabel ?? placeholder}
        align="start"
        className="ui:w-auto ui:p-3"
        // The calendar focuses the chosen day, or today, itself.
        onOpenAutoFocus={(event) => event.preventDefault()}
      >
        <Calendar
          mode="single"
          autoFocus
          defaultMonth={day}
          selected={day}
          onSelect={pick}
        />
      </PopoverContent>
    </Popover>
  );
}
