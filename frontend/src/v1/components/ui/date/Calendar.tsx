import { cn } from "@v1/lib/cn";
import { ChevronLeft, ChevronRight } from "lucide-react";
import type { JSX } from "react";
import {
  type ChevronProps,
  DayPicker,
  type DayPickerProps,
} from "react-day-picker";

const NAV_BUTTON =
  "ui:inline-flex ui:size-7 ui:cursor-pointer ui:items-center ui:justify-center ui:rounded-sm ui:border-0 ui:bg-transparent ui:p-0 ui:text-muted-foreground ui:outline-none ui:hover:bg-accent ui:hover:text-foreground ui:focus-visible:focus-ring ui:aria-disabled:cursor-not-allowed ui:aria-disabled:opacity-50";

/** A chosen day, or either end of a chosen range. */
const CHOSEN =
  "ui:[&>button]:bg-primary ui:[&>button]:font-semibold ui:[&>button]:text-primary-foreground ui:[&>button]:hover:bg-primary/90";

const CLASS_NAMES = {
  root: "ui:relative ui:text-body-small ui:text-popover-foreground",
  months: "ui:flex ui:flex-wrap ui:gap-6",
  month: "ui:flex ui:flex-col ui:gap-2",
  month_caption: "ui:flex ui:h-7 ui:items-center ui:justify-center",
  caption_label: "ui:font-semibold",
  nav: "ui:absolute ui:inset-x-0 ui:top-0 ui:flex ui:justify-between",
  button_previous: NAV_BUTTON,
  button_next: NAV_BUTTON,
  chevron: "ui:size-4",
  month_grid: "ui:border-collapse",
  weekday:
    "ui:size-8 ui:p-0 ui:text-caption ui:font-medium ui:text-muted-foreground",
  day: "ui:p-0 ui:py-px ui:text-center",
  day_button:
    "ui:size-8 ui:cursor-pointer ui:rounded-md ui:border ui:border-transparent ui:bg-transparent ui:p-0 ui:text-body-small ui:text-inherit ui:outline-none ui:hover:bg-accent ui:focus-visible:focus-ring ui:disabled:cursor-not-allowed ui:aria-disabled:cursor-not-allowed",
  today: "ui:[&>button]:border-border",
  disabled: "ui:opacity-50",
  hidden: "ui:invisible",
};

const SINGLE = { ...CLASS_NAMES, selected: CHOSEN };

const RANGE = {
  ...CLASS_NAMES,
  range_start: cn("ui:rounded-l-md ui:bg-primary-muted", CHOSEN),
  range_end: cn("ui:rounded-r-md ui:bg-primary-muted", CHOSEN),
  range_middle: "ui:bg-primary-muted ui:text-primary",
};

function Chevron({ orientation, className }: ChevronProps): JSX.Element {
  const Icon = orientation === "left" ? ChevronLeft : ChevronRight;
  return <Icon aria-hidden className={className} />;
}

/** The month grid both pickers share: arrows, Home, End and Page Up or Down move the day. */
export function Calendar(props: DayPickerProps): JSX.Element {
  return (
    <DayPicker
      weekStartsOn={0}
      classNames={props.mode === "range" ? RANGE : SINGLE}
      components={{ Chevron }}
      {...props}
    />
  );
}
