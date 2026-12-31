import { screen, waitFor, within } from "@testing-library/react";
import { Field } from "@v1/components/ui/form";
import { type DateRangeValue, RANGE_PRESETS } from "@v1/lib/datetime";
import { renderV1 } from "@v1/test";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DatePicker, type DatePickerProps, DateRangePicker } from "./index";

const PRESETS = [RANGE_PRESETS.last7Days, RANGE_PRESETS.last30Days];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 7, 20, 12, 30) });
});
afterEach(() => {
  vi.useRealTimers();
});

const day = (name: RegExp) => screen.getByRole("button", { name });
const panel = () => screen.queryByRole("dialog", { name: "Date range" });

function setupRange(start: DateRangeValue = { preset: "last-30-days" }) {
  const onValueChange = vi.fn();
  function Harness() {
    const [value, setValue] = useState(start);
    return (
      <DateRangePicker
        value={value}
        presets={PRESETS}
        onValueChange={(next) => {
          onValueChange(next);
          setValue(next);
        }}
      />
    );
  }
  const { user } = renderV1(<Harness />);
  const trigger = screen.getByRole("button", { name: /^Date range/ });
  return { user, trigger, onValueChange };
}

describe("DateRangePicker", () => {
  it("opens on the applied range, over two months", async () => {
    const { user, trigger } = setupRange();
    expect(trigger).toHaveAccessibleName("Date range: Last 30 days");
    await user.click(trigger);
    expect(screen.getByRole("grid", { name: "July 2026" })).toBeVisible();
    expect(screen.getByRole("grid", { name: "August 2026" })).toBeVisible();
    expect(day(/^Last 30 days$/)).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("21 Jul – 20 Aug 2026 · 31 days")).toBeVisible();
    expect(day(/August 21st/)).toBeDisabled();
  });

  it("changes nothing until Apply", async () => {
    const { user, trigger, onValueChange } = setupRange();
    await user.click(trigger);
    await user.click(day(/^Last 7 days$/));
    expect(screen.getByText("13 Aug – 20 Aug 2026 · 8 days")).toBeVisible();
    await user.keyboard("{Escape}");
    expect(panel()).not.toBeInTheDocument();
    expect(onValueChange).not.toHaveBeenCalled();
    await user.click(trigger);
    expect(day(/^Last 30 days$/)).toHaveAttribute("aria-pressed", "true");
    await user.click(day(/^Last 7 days$/));
    await user.click(day(/^Apply$/));
    expect(onValueChange).toHaveBeenCalledExactlyOnceWith({
      preset: "last-7-days",
    });
    expect(trigger).toHaveAccessibleName("Date range: Last 7 days");
  });

  it("takes two days in either order, and one day as a range", async () => {
    const { user, trigger, onValueChange } = setupRange();
    await user.click(trigger);
    await user.click(day(/August 10th/));
    expect(day(/^Apply$/)).toBeDisabled();
    expect(screen.getByText("10 Aug 2026 – pick the last day")).toBeVisible();
    expect(day(/^Custom range$/)).toHaveAttribute("aria-pressed", "true");
    await user.click(day(/July 5th/));
    await user.click(day(/^Apply$/));
    expect(onValueChange).toHaveBeenLastCalledWith({
      from: "2026-07-05",
      to: "2026-08-10",
    });
    expect(trigger).toHaveAccessibleName("Date range: 5 Jul – 10 Aug 2026");
    await user.click(trigger);
    await user.click(day(/August 3rd/));
    await user.click(day(/August 3rd/));
    expect(screen.getByText("3 Aug 2026 · 1 day")).toBeVisible();
  });

  it("keeps the days on show when Custom range is chosen", async () => {
    const { user, trigger, onValueChange } = setupRange();
    await user.click(trigger);
    await user.click(day(/^Custom range$/));
    await user.click(day(/^Apply$/));
    expect(onValueChange).toHaveBeenCalledWith({
      from: "2026-07-21",
      to: "2026-08-20",
    });
  });

  it("works from the keyboard alone", async () => {
    const { user, trigger, onValueChange } = setupRange({
      from: "2026-08-10",
      to: "2026-08-12",
    });
    await user.tab();
    expect(trigger).toHaveFocus();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(day(/^Last 7 days$/)).toHaveFocus());
    // Presets, then the month button (the next month is out of reach), then the days.
    await user.tab();
    await user.tab();
    await user.tab();
    expect(day(/Previous Month/)).toHaveFocus();
    await user.tab();
    expect(day(/August 10th/)).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(day(/August 11th/)).toHaveFocus();
    await user.keyboard("{ArrowUp}");
    expect(day(/August 4th/)).toHaveFocus();
    await user.keyboard("{Home}");
    expect(day(/August 2nd/)).toHaveFocus();
    await user.keyboard("{End}");
    expect(day(/August 8th/)).toHaveFocus();
    await user.keyboard("{PageUp}");
    expect(day(/July 8th/)).toHaveFocus();
    await user.keyboard("{Enter}{PageDown}{Enter}");
    await user.tab();
    expect(day(/^Apply$/)).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(onValueChange).toHaveBeenCalledExactlyOnceWith({
      from: "2026-07-08",
      to: "2026-08-08",
    });
    expect(panel()).not.toBeInTheDocument();
    await waitFor(() => expect(trigger).toHaveFocus());
  });
});

function setupDay(props: Partial<DatePickerProps> = {}) {
  const onValueChange = vi.fn();
  const { user, container } = renderV1(
    <Field label="Expires on">
      <DatePicker
        value="2026-08-20"
        onValueChange={onValueChange}
        name="expires"
        {...props}
      />
    </Field>,
  );
  const trigger = screen.getByRole("button", { name: "Expires on" });
  return { user, container, trigger, onValueChange };
}

describe("DatePicker", () => {
  it("opens on the chosen day and picks another from the keyboard", async () => {
    const { user, container, trigger, onValueChange } = setupDay();
    expect(trigger).toHaveAccessibleDescription("20 Aug 2026");
    expect(container.querySelector('input[name="expires"]')).toHaveValue(
      "2026-08-20",
    );
    await user.click(trigger);
    const dialog = screen.getByRole("dialog");
    await waitFor(() =>
      expect(
        within(dialog).getByRole("button", { name: /August 20th/ }),
      ).toHaveFocus(),
    );
    await user.keyboard("{ArrowDown}{Enter}");
    expect(onValueChange).toHaveBeenCalledExactlyOnceWith("2026-08-27");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("clears on the chosen day only when it may", async () => {
    const kept = setupDay();
    await kept.user.click(kept.trigger);
    await kept.user.click(day(/August 20th/));
    expect(kept.onValueChange).not.toHaveBeenCalled();
  });

  it("clears when clearable", async () => {
    const { user, trigger, onValueChange } = setupDay({ clearable: true });
    await user.click(trigger);
    await user.click(day(/August 20th/));
    expect(onValueChange).toHaveBeenCalledExactlyOnceWith("");
  });

  it.each([
    { disabled: true },
    { readOnly: true },
  ])("stays shut with %o", async (props) => {
    const { user, trigger } = setupDay(props);
    await user.click(trigger);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows the placeholder for text that is not a day", () => {
    const { trigger } = setupDay({ value: "soon" });
    expect(trigger).toHaveAccessibleDescription("Pick a date");
  });
});
