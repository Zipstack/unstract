import { act, screen } from "@testing-library/react";
import { DataTable } from "@v1/components/ui/data-table";
import { KeyValueList } from "@v1/components/ui/display";
import { Drawer } from "@v1/components/ui/overlay";
import { renderV1 } from "@v1/test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DateTime, RelativeTime, ScheduleText } from "./index";

const AT = "2026-08-24T07:30:00Z";
const ZONE = process.env.TZ;

beforeEach(() => {
  process.env.TZ = "Asia/Kolkata";
});
afterEach(() => {
  vi.useRealTimers();
  if (ZONE === undefined) {
    delete process.env.TZ;
  } else {
    process.env.TZ = ZONE;
  }
});

describe("the same instant on three screens", () => {
  // Each API sends the instant its own way: Z, an offset, or no zone (UTC).
  const list = (
    <DataTable
      label="Runs"
      columns={[
        {
          id: "at",
          header: "Last run",
          cell: (row: { id: string; at: string }) => (
            <DateTime format="table" value={row.at} />
          ),
        },
      ]}
      rows={[{ id: "1", at: AT }]}
      getRowId={(row) => row.id}
      getRowLabel={(row) => row.id}
    />
  );
  const drawer = (
    <Drawer title="Run" defaultOpen>
      <DateTime format="table" value="2026-08-24T13:00:00+05:30" />
    </Drawer>
  );
  const summary = (
    <KeyValueList
      items={[
        {
          label: "Started",
          value: <DateTime format="table" value="2026-08-24T07:30:00" />,
        },
      ]}
    />
  );

  it.each([
    ["a list", list],
    ["a drawer", drawer],
    ["a summary", summary],
  ])("renders identically in %s", (_name, element) => {
    renderV1(element);
    const time = screen.getByText("Aug 24, 2026 1:00 PM IST");
    expect(time.outerHTML).toBe(
      '<time data-slot="date-time" datetime="2026-08-24T07:30:00.000Z" title="Aug 24, 2026 1:00 PM IST">Aug 24, 2026 1:00 PM IST</time>',
    );
  });
});

describe("DateTime", () => {
  it("stacks the table form on two lines with the same text", () => {
    const { container } = renderV1(
      <DateTime format="table" stacked value={AT} />,
    );
    expect(container.querySelector("time")).toHaveTextContent(
      "Aug 24, 2026 1:00 PM IST",
    );
    expect(screen.getByText("1:00 PM IST")).toBeInTheDocument();
  });

  it("shows a dash, not a time, for a missing value", () => {
    const { container } = renderV1(<DateTime format="detail" value={null} />);
    expect(screen.getByText("—")).toBeInTheDocument();
    expect(container.querySelector("time")).toBeNull();
  });
});

describe("RelativeTime", () => {
  it("moves on by itself", () => {
    vi.useFakeTimers({ now: new Date("2026-08-24T07:32:00Z") });
    renderV1(<RelativeTime value={AT} />);
    const time = screen.getByText("2 minutes ago");
    expect(time).toHaveAttribute("title", "Aug 24, 2026 1:00 PM IST");
    act(() => vi.advanceTimersByTime(60_000));
    expect(time).toHaveTextContent("3 minutes ago");
  });
});

describe("ScheduleText", () => {
  it("says a schedule in words, with its expression on hover", () => {
    renderV1(<ScheduleText cron="53 6 * * *" />);
    expect(screen.getByText("At 06:53 AM UTC")).toHaveAttribute(
      "title",
      "53 6 * * *",
    );
  });

  it("shows an expression it cannot read as written, and a dash for none", () => {
    renderV1(
      <>
        <ScheduleText cron="soon" />
        <ScheduleText cron="" />
      </>,
    );
    expect(screen.getByText("soon")).toBeInTheDocument();
    expect(screen.getByText("—")).toBeInTheDocument();
  });
});
