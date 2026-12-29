import { Button } from "@v1/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@v1/components/ui/overlay";
import { cn } from "@v1/lib/cn";
import {
  type DateRangeValue,
  formatDay,
  formatDayRange,
  formatTimeRange,
  presetOf,
  type RangePreset,
  resolveRange,
} from "@v1/lib/datetime";
import { differenceInCalendarDays } from "date-fns";
import { CalendarDays } from "lucide-react";
import { type JSX, useState } from "react";
import { Calendar } from "./Calendar";
import { useRangeDraft } from "./useRangeDraft";

export type DateRangePickerProps = Readonly<{
  value: DateRangeValue;
  /** Called on Apply. */
  onValueChange: (value: DateRangeValue) => void;
  /** The named ranges offered, in order; "Custom range" follows them. */
  presets: readonly RangePreset[];
  /** Names the control and its panel. */
  label?: string;
  /** Shows a preset's start and end times beside its name. */
  showTimes?: boolean;
  /** Which edge of the trigger the panel lines up with. */
  align?: "start" | "end";
  disabled?: boolean;
  /** Classes for the trigger. */
  className?: string;
  "data-testid"?: string;
}>;

/** A range of days, from presets or two months of calendar; nothing changes until Apply. */
export function DateRangePicker({
  value,
  onValueChange,
  presets,
  label = "Date range",
  showTimes = false,
  align = "end",
  disabled,
  className,
  "data-testid": testId,
}: DateRangePickerProps): JSX.Element {
  const [open, setOpen] = useState(false);
  const apply = (next: DateRangeValue) => {
    onValueChange(next);
    setOpen(false);
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          leadingIcon={CalendarDays}
          disabled={disabled}
          data-slot="date-range-picker"
          data-testid={testId}
          className={className}
        >
          <span className="ui:sr-only">{label}: </span>
          <TriggerText value={value} presets={presets} showTimes={showTimes} />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        aria-label={label}
        align={align}
        className="ui:w-auto ui:p-0"
      >
        <RangePanel value={value} presets={presets} onApply={apply} />
      </PopoverContent>
    </Popover>
  );
}

function TriggerText({
  value,
  presets,
  showTimes,
}: Pick<DateRangePickerProps, "value" | "presets" | "showTimes">) {
  const preset = presetOf(value, presets);
  const { from, to } = resolveRange(value, presets);
  if (!preset) {
    return <span>{formatDayRange(from, to)}</span>;
  }
  return (
    <>
      <span>{preset.label}</span>
      {showTimes ? (
        <span className="ui:font-normal ui:text-muted-foreground">
          {formatTimeRange(from, to)}
        </span>
      ) : null}
    </>
  );
}

type RangePanelProps = Readonly<{
  value: DateRangeValue;
  presets: readonly RangePreset[];
  onApply: (value: DateRangeValue) => void;
}>;

/** The open panel; mounted on open, so its draft always starts from the applied value. */
function RangePanel({ value, presets, onApply }: RangePanelProps) {
  const range = useRangeDraft(value, presets);
  const { complete, draft, from, to } = range;
  const chosen = "preset" in draft ? draft.preset : null;
  return (
    <div className="ui:flex ui:flex-col ui:sm:flex-row">
      <fieldset className="ui:m-0 ui:flex ui:min-w-40 ui:flex-col ui:gap-1 ui:border-0 ui:border-solid ui:border-border ui:p-2 ui:max-sm:border-b ui:sm:border-r">
        <legend className="ui:sr-only">Presets</legend>
        {presets.map((preset) => (
          <PresetButton
            key={preset.id}
            label={preset.label}
            chosen={chosen === preset.id}
            onChoose={() => range.choosePreset(preset)}
          />
        ))}
        <PresetButton
          label="Custom range"
          chosen={chosen === null}
          onChoose={range.chooseCustom}
        />
      </fieldset>
      <div className="ui:flex ui:flex-col">
        <div className="ui:p-4">
          <Calendar
            mode="range"
            numberOfMonths={2}
            month={range.month}
            onMonthChange={range.setMonth}
            endMonth={range.now}
            disabled={{ after: range.now }}
            selected={{ from, to }}
            onSelect={(_, day) => range.pickDay(day)}
          />
        </div>
        <div className="ui:mt-auto ui:flex ui:items-center ui:justify-between ui:gap-4 ui:border-0 ui:border-t ui:border-solid ui:border-border ui:px-4 ui:py-3">
          <p
            aria-live="polite"
            className="ui:m-0 ui:text-body-small ui:text-muted-foreground"
          >
            {complete ? describeRange(from, to) : pickEnd(from)}
          </p>
          <Button
            disabled={!complete}
            onClick={() => complete && onApply(complete)}
          >
            Apply
          </Button>
        </div>
      </div>
    </div>
  );
}

const pickEnd = (from: Date) => `${formatDay(from)} – pick the last day`;

function describeRange(from: Date, to: Date): string {
  const days = differenceInCalendarDays(to, from) + 1;
  return `${formatDayRange(from, to)} · ${days} day${days === 1 ? "" : "s"}`;
}

type PresetButtonProps = Readonly<{
  label: string;
  chosen: boolean;
  onChoose: () => void;
}>;

function PresetButton({ label, chosen, onChoose }: PresetButtonProps) {
  return (
    <Button
      variant="ghost"
      aria-pressed={chosen}
      onClick={onChoose}
      className={cn(
        "ui:justify-start ui:font-normal",
        chosen &&
          "ui:bg-primary-muted ui:text-primary ui:not-disabled:hover:bg-primary-muted",
      )}
    >
      {label}
    </Button>
  );
}
