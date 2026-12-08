import { screen } from "@testing-library/react";
import { renderV1 } from "@v1/test";
import { describe, expect, it, vi } from "vitest";
import { Avatar } from "./Avatar";
import { AvatarGroup } from "./AvatarGroup";
import { Badge } from "./Badge";
import {
  RunHistoryBar,
  type RunHistoryRun,
  runStatusName,
  runStatusTone,
} from "./RunHistoryBar";
import { StatusChip } from "./StatusChip";

describe("runStatusTone", () => {
  // Workflow execution statuses, then a pipeline's last_run_status.
  it.each([
    ["COMPLETED", "done"],
    ["ERROR", "failed"],
    ["PARTIAL_SUCCESS", "waiting"],
    ["EXECUTING", "waiting"],
    ["PENDING", "waiting"],
    ["STOPPED", "not-started"],
    ["SUCCESS", "done"],
    ["FAILURE", "failed"],
    ["INPROGRESS", "waiting"],
    ["RESTARTING", "waiting"],
    ["YET_TO_START", "not-started"],
    ["PAUSED", "not-started"],
    ["completed", "done"],
    ["Error", "failed"],
    ["QUEUED", "not-started"],
    ["", "not-started"],
  ])("maps %s to %s", (status, tone) => {
    expect(runStatusTone(status)).toBe(tone);
  });
});

describe("runStatusName", () => {
  it.each([
    ["COMPLETED", "Done"],
    ["ERROR", "Failed"],
    ["PARTIAL_SUCCESS", "Partial"],
    ["EXECUTING", "Running"],
    ["PENDING", "Queued"],
    ["STOPPED", "Stopped"],
    ["SUCCESS", "Done"],
    ["FAILURE", "Failed"],
    ["INPROGRESS", "Running"],
    ["RESTARTING", "Restarting"],
    ["YET_TO_START", "Not started"],
    ["PAUSED", "Paused"],
    ["partial_success", "Partial"],
    ["QUEUED_FOR_RETRY", "Queued for retry"],
    ["custom", "Custom"],
    ["", "Unknown"],
    ["_", "Unknown"],
  ])("names %s %s", (status, name) => {
    expect(runStatusName(status)).toBe(name);
  });
});

const run = (id: string, status: string, at?: string): RunHistoryRun => ({
  id,
  status,
  at,
});

describe("RunHistoryBar", () => {
  it("shows the last five runs, oldest on the left", () => {
    const runs = ["a", "b", "c", "d", "e", "f", "g"].map((id) =>
      run(id, "COMPLETED", `run ${id}`),
    );
    renderV1(<RunHistoryBar runs={runs} onSelect={vi.fn()} />);
    const names = screen
      .getAllByRole("button")
      .map((b) => b.getAttribute("aria-label"));
    expect(names).toEqual([
      "Done, run at run c",
      "Done, run at run d",
      "Done, run at run e",
      "Done, run at run f",
      "Done, run at run g",
    ]);
  });

  it("renders only the runs that exist, as text without onSelect", () => {
    renderV1(
      <RunHistoryBar
        runs={[run("a", "ERROR", "1 Dec"), run("b", "partial_success")]}
      />,
    );
    expect(screen.queryByRole("button")).toBeNull();
    const items = screen.getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([
      "Failed, run at 1 Dec",
      "Partial",
    ]);
    expect(screen.getByRole("list", { name: "Recent runs" })).toBeTruthy();
  });

  it("uses label as the pill text", () => {
    renderV1(
      <RunHistoryBar
        runs={[{ id: "a", status: "ERROR", label: "Crashed", at: "1 Dec" }]}
        onSelect={vi.fn()}
      />,
    );
    const pill = screen.getByRole("button", { name: "Crashed, run at 1 Dec" });
    expect(pill.textContent).toBe("Crashed");
  });

  it("calls onSelect with the run on click, Enter and Space", async () => {
    const onSelect = vi.fn();
    const runs = [run("a", "COMPLETED", "28 Nov 09:12"), run("b", "ERROR")];
    const { user } = renderV1(
      <RunHistoryBar runs={runs} onSelect={onSelect} />,
    );
    await user.click(
      screen.getByRole("button", { name: "Done, run at 28 Nov 09:12" }),
    );
    expect(onSelect).toHaveBeenLastCalledWith(runs[0]);
    // The click left focus on the first pill.
    await user.tab();
    expect(screen.getByRole("button", { name: "Failed" })).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(onSelect).toHaveBeenLastCalledWith(runs[1]);
    await user.keyboard(" ");
    expect(onSelect).toHaveBeenCalledTimes(3);
  });

  it("says there are no runs when empty", () => {
    renderV1(<RunHistoryBar runs={[]} />);
    expect(screen.getByText("No runs yet")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });
});

describe("StatusChip", () => {
  it("reads as its label, with the dot hidden", () => {
    renderV1(<StatusChip tone="failed">Failed</StatusChip>);
    const chip = document.querySelector('[data-slot="status-chip"]');
    expect(chip?.textContent).toBe("Failed");
    expect(chip?.getAttribute("data-tone")).toBe("failed");
    const dot = chip?.querySelector('[data-slot="status-dot"]');
    expect(dot?.getAttribute("aria-hidden")).toBe("true");
  });
});

describe("Badge", () => {
  it("renders its content in the chosen variant", () => {
    renderV1(<Badge variant="count">12</Badge>);
    const badge = screen.getByText("12");
    expect(badge.getAttribute("data-variant")).toBe("count");
  });
});

describe("Avatar", () => {
  it("is one image named after the person, showing initials", () => {
    renderV1(<Avatar name="Grace Brewster Hopper" />);
    const avatar = screen.getByRole("img", { name: "Grace Brewster Hopper" });
    // The first letters of the first two words, as everywhere in v1.
    expect(avatar.textContent).toBe("GB");
  });

  it("shows given initials in place of the derived ones", () => {
    renderV1(<Avatar name="Ada Lovelace" initials="A" />);
    expect(screen.getByRole("img", { name: "Ada Lovelace" }).textContent).toBe(
      "A",
    );
  });

  it("is hidden from screen readers when decorative", () => {
    const { container } = renderV1(<Avatar name="Ada Lovelace" decorative />);
    expect(screen.queryByRole("img")).toBeNull();
    expect(container.querySelector('[data-slot="avatar"]')).toHaveAttribute(
      "aria-hidden",
      "true",
    );
  });

  it.each([
    ["neutral", "ui:bg-input"],
    ["primary", "ui:bg-primary"],
    ["primary-muted", "ui:bg-primary-muted"],
  ] as const)("tone %s fills with %s", (tone, fill) => {
    renderV1(<Avatar name="Ada Lovelace" tone={tone} />);
    expect(screen.getByRole("img")).toHaveClass(fill);
  });
});

describe("AvatarGroup", () => {
  const people = ["Ann Lee", "Bo Chan", "Cy Dee", "Di Eve", "Ed Fox"].map(
    (name, i) => ({ id: String(i), name }),
  );

  it("shows max avatars and names the rest as a count", () => {
    renderV1(<AvatarGroup people={people} max={3} />);
    const group = screen.getByRole("group", { name: "5 people" });
    expect(group.querySelectorAll('[data-slot="avatar"]')).toHaveLength(3);
    const more = screen.getByRole("img", { name: "2 more" });
    expect(more.textContent).toBe("+2");
  });

  it("treats a negative max as zero", () => {
    renderV1(<AvatarGroup people={people} max={-1} />);
    const group = screen.getByRole("group", { name: "5 people" });
    expect(group.querySelectorAll('[data-slot="avatar"]')).toHaveLength(0);
    expect(screen.getByRole("img", { name: "5 more" })).toBeTruthy();
  });

  it("has no overflow when everyone fits", () => {
    renderV1(<AvatarGroup people={people.slice(0, 1)} />);
    expect(screen.getByRole("group", { name: "1 person" })).toBeTruthy();
    expect(screen.queryByText(/^\+/)).toBeNull();
  });
});
