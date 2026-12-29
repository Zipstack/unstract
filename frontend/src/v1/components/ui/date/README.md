# Dates and times

The one formatter and the pickers for every date in v1 (P1-T19, UN-4362).
Components come from `@v1/components/ui/date`, plain functions from
`@v1/lib/datetime`. `date-fns` is the only date library in v1; lint rejects
the others.

## Which format

Each context has one format, so an instant reads the same on every screen.
Times are in the browser's time zone.

| Where | Component | Function | Reads |
| --- | --- | --- | --- |
| Table cell | `<DateTime format="table">`, `stacked` for two lines | `formatTable` | `Aug 24, 2026 1:00 PM IST` |
| Drawer, dashboard activity | `<DateTime format="detail">` | `formatDetail` | `24 Aug, 13:00` |
| A day without its time | `<DateTime format="day">` | `formatDay` | `3 Feb 2026` |
| Caption, chart axis | `<DateTime format="caption">` | `formatCaption` | `10 Aug` |
| Range of days | | `formatDayRange` | `21 Jul – 20 Aug 2026` |
| Span of time | | `formatTimeRange` | `24 Aug, 12:00 → 12:01` |
| Elapsed time | `<RelativeTime>`, `short` | `formatRelative` | `2 minutes ago`, `2m ago` |
| Duration, in seconds | | `formatDuration`, `short` | `0:01:12`, `4.2s` |
| Cron schedule | `<ScheduleText>` | `describeSchedule` | `At 06:53 AM UTC` |

- `detail` and `caption` add the year when it is not this year.
- A relative time becomes the day after 7 days, and updates every minute.
- A missing or unreadable time is a dash.
- Pass what the API sent: ISO text, epoch milliseconds or a `Date`. A
  date-time without a zone is read as UTC; a plain day (`2026-08-10`) never
  shifts.
- Schedules run in UTC, so a schedule's clock times say so.

## DatePicker

A form control inside `Field`. `value` is the day as `2026-08-20`, or "";
`clearable` lets a click on the chosen day clear it.

## DateRangePicker

```tsx
const PRESETS = [RANGE_PRESETS.last7Days, RANGE_PRESETS.last30Days];

<DateRangePicker value={range} onValueChange={setRange} presets={PRESETS} />;
```

- `value` is `{ preset: "last-30-days" }` or `{ from: "2026-07-21", to:
  "2026-08-20" }`, both days included. A preset stays a preset, so it moves
  with the clock.
- `presets` are the page's own, from `RANGE_PRESETS` or `{ id, label, span }`
  (a billing cycle). The value must name one of them.
- `showTimes` adds a preset's start and end times to the trigger.
- For the API, call `resolveRange(value, PRESETS)` inside the query function
  and key the query on `value`: a key holding "now" would refetch forever.
- For the URL, `rangeToText` and `rangeFromText`, which gives null for text
  that is not a range the page offers.
- Days after today cannot be picked.

## Keyboard

- Enter or Space opens a picker; Escape closes it without a change.
- In the calendar: arrows move by day and week, Home and End to the ends of
  the week, Page Up and Page Down by month (with Shift, by year), Enter picks.
- In the range picker, Tab goes through the presets, the month buttons, the
  days and Apply. The first day picked starts the range and the second ends
  it, in either order.
