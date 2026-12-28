import { act, fireEvent, screen, within } from "@testing-library/react";
import { Button, IconButton } from "@v1/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@v1/components/ui/menu";
import { ACTION_ICONS } from "@v1/lib/icons";
import { renderV1 } from "@v1/test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Popover, PopoverContent, PopoverTrigger } from "./Popover";
import { TOOLTIP_DELAY_MS, Tooltip } from "./Tooltip";

function setup() {
  return renderV1(
    <>
      <Button>Before</Button>
      <Tooltip content="Copy endpoint">
        <IconButton aria-label="Copy" icon={ACTION_ICONS.copy} />
      </Tooltip>
    </>,
    { userEventOptions: { advanceTimers: vi.advanceTimersByTime } },
  );
}

const copyButton = () => screen.getByRole("button", { name: "Copy" });

describe("Tooltip", () => {
  beforeEach(() => {
    // Real time keeps user-event moving; the delays themselves are advanced by hand.
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows at once on keyboard focus and describes its trigger", async () => {
    const { user } = setup();
    await user.tab();
    await user.tab();
    expect(copyButton()).toHaveFocus();
    expect(screen.getByRole("tooltip")).toHaveTextContent("Copy endpoint");
    expect(copyButton()).toHaveAccessibleDescription("Copy endpoint");
  });

  it("never shows while disabled, and shows once enabled, on the same trigger", async () => {
    const tip = (disabled: boolean) => (
      <Tooltip content="Copy endpoint" disabled={disabled}>
        <IconButton aria-label="Copy" icon={ACTION_ICONS.copy} />
      </Tooltip>
    );
    const { rerender } = renderV1(tip(true));
    const copy = copyButton();
    act(() => copy.focus());
    await act(() => vi.advanceTimersByTimeAsync(TOOLTIP_DELAY_MS));
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(copy).not.toHaveAccessibleDescription();
    rerender(tip(false));
    expect(copyButton()).toBe(copy);
    act(() => copy.blur());
    act(() => copy.focus());
    expect(screen.getByRole("tooltip")).toHaveTextContent("Copy endpoint");
  });

  it("does not show on focus the keyboard did not bring", () => {
    const onFocus = vi.fn();
    renderV1(
      <Tooltip content="Copy endpoint" onFocus={onFocus}>
        <IconButton aria-label="Copy" icon={ACTION_ICONS.copy} />
      </Tooltip>,
    );
    // happy-dom matches :focus-visible on any focus; a browser does not after a mouse click.
    const copy = copyButton();
    const matches = vi.spyOn(copy, "matches").mockReturnValue(false);
    act(() => copy.focus());
    expect(matches).toHaveBeenCalledWith(":focus-visible");
    expect(onFocus).toHaveBeenCalledOnce();
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("leaves the wrapped control's own focus handling alone", () => {
    renderV1(
      <DropdownMenu defaultOpen>
        <DropdownMenuTrigger>Actions</DropdownMenuTrigger>
        <DropdownMenuContent>
          <Tooltip content="Change the name">
            <DropdownMenuItem>Rename</DropdownMenuItem>
          </Tooltip>
        </DropdownMenuContent>
      </DropdownMenu>,
    );
    const item = screen.getByRole("menuitem", { name: "Rename" });
    vi.spyOn(item, "matches").mockReturnValue(false);
    act(() => item.focus());
    expect(item).toHaveAttribute("data-highlighted");
  });

  it("shows on hover only after the delay", () => {
    // A clock without wall time, so a slow runner cannot open it early.
    vi.useRealTimers();
    vi.useFakeTimers();
    setup();
    fireEvent.pointerMove(copyButton());
    act(() => vi.advanceTimersByTime(TOOLTIP_DELAY_MS - 1));
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
  });

  it("passes a parent asChild's props to its trigger", async () => {
    const { user } = renderV1(
      <Popover>
        <PopoverTrigger asChild>
          <Tooltip content="Profile details">
            <IconButton aria-label="Profile" icon={ACTION_ICONS.view} />
          </Tooltip>
        </PopoverTrigger>
        <PopoverContent title="test3">x</PopoverContent>
      </Popover>,
      { userEventOptions: { advanceTimers: vi.advanceTimersByTime } },
    );
    const trigger = screen.getByRole("button", { name: "Profile" });
    await user.click(trigger);
    expect(screen.getByRole("dialog", { name: "test3" })).toBeInTheDocument();
    // Radix returns focus through the trigger ref the parent passed.
    await user.keyboard("{Escape}");
    expect(trigger).toHaveFocus();
  });

  it("hides on Escape and leaves focus on the trigger", async () => {
    const { user } = setup();
    await user.tab();
    await user.tab();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(copyButton()).toHaveFocus();
  });

  it("hides when the pointer moves away", async () => {
    const { user } = setup();
    await user.hover(copyButton());
    await act(async () => {
      vi.advanceTimersByTime(TOOLTIP_DELAY_MS);
    });
    await user.unhover(copyButton());
    // Then on, past Radix's grace area between the trigger and the tooltip.
    await user.pointer({
      target: screen.getByRole("button", { name: "Before" }),
      coords: { clientX: 400, clientY: 400 },
    });
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("shows a bold title above the content and describes its trigger by the content", async () => {
    const { user } = renderV1(
      <Tooltip title="ETL Pipelines" content="Run a workflow on a schedule">
        <IconButton aria-label="ETL" icon={ACTION_ICONS.copy} />
      </Tooltip>,
      { userEventOptions: { advanceTimers: vi.advanceTimersByTime } },
    );
    await user.tab();
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("Run a workflow on a schedule");
    const surface = document.querySelector<HTMLElement>(
      '[data-slot="tooltip"]',
    );
    if (!surface) {
      throw new Error("no tooltip surface");
    }
    expect(surface).toHaveTextContent(
      "ETL PipelinesRun a workflow on a schedule",
    );
    expect(within(surface).getByText("ETL Pipelines")).toHaveClass(
      "ui:font-semibold",
    );
    expect(
      screen.getByRole("button", { name: "ETL" }),
    ).toHaveAccessibleDescription("Run a workflow on a schedule");
  });

  it("takes text only", () => {
    const icon = <IconButton aria-label="Copy" icon={ACTION_ICONS.copy} />;
    // @ts-expect-error a tooltip never holds interactive content
    const interactive = <Tooltip content={<a href="#x">x</a>}>{icon}</Tooltip>;
    expect(interactive).toBeTruthy();
  });
});
