import { fireEvent, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  isEditableTarget,
  searchKeyShortcuts,
  searchTooltip,
  useGlobalSearchShortcut,
} from "./shortcut";

function Probe({ onOpen }: Readonly<{ onOpen: () => void }>) {
  useGlobalSearchShortcut(onOpen);
  return (
    <div>
      <input aria-label="Name" />
      <div contentEditable data-testid="editor" />
      <button type="button">Plain</button>
    </div>
  );
}

const stubPlatform = (platform: string) =>
  vi.stubGlobal("navigator", { ...navigator, platform });

describe("useGlobalSearchShortcut", () => {
  it("opens on Ctrl+K off Apple platforms and on ⌘K on a Mac", () => {
    stubPlatform("Win32");
    const onOpen = vi.fn();
    const { unmount } = render(<Probe onOpen={onOpen} />);
    fireEvent.keyDown(document.body, { key: "k", code: "KeyK", ctrlKey: true });
    expect(onOpen).toHaveBeenCalledTimes(1);
    unmount();

    stubPlatform("MacIntel");
    const onMac = vi.fn();
    render(<Probe onOpen={onMac} />);
    fireEvent.keyDown(document.body, { key: "k", code: "KeyK", metaKey: true });
    expect(onMac).toHaveBeenCalledTimes(1);
  });

  it("opens on / outside fields, and not inside an input or editable region", () => {
    const onOpen = vi.fn();
    const { getByLabelText, getByRole, getByTestId } = render(
      <Probe onOpen={onOpen} />,
    );
    fireEvent.keyDown(getByRole("button", { name: "Plain" }), { key: "/" });
    expect(onOpen).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(getByLabelText("Name"), { key: "/" });
    fireEvent.keyDown(getByTestId("editor"), { key: "/" });
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("ignores / with a modifier, or one another control already handled", () => {
    const onOpen = vi.fn();
    render(<Probe onOpen={onOpen} />);
    fireEvent.keyDown(document.body, { key: "/", ctrlKey: true });
    fireEvent.keyDown(document.body, { key: "/", metaKey: true });
    fireEvent.keyDown(document.body, { key: "/", altKey: true });
    const handled = new KeyboardEvent("keydown", {
      key: "/",
      cancelable: true,
      bubbles: true,
    });
    handled.preventDefault();
    document.body.dispatchEvent(handled);
    expect(onOpen).not.toHaveBeenCalled();
  });

  it("ignores / typed while an input method is composing", () => {
    const onOpen = vi.fn();
    render(<Probe onOpen={onOpen} />);
    fireEvent.keyDown(document.body, { key: "/", isComposing: true });
    expect(onOpen).not.toHaveBeenCalled();
  });

  // A modal Radix layer sets pointer-events: none on body while it is open.
  it("stands down while a modal dialog or menu is open", () => {
    stubPlatform("Win32");
    const onOpen = vi.fn();
    render(<Probe onOpen={onOpen} />);
    document.body.style.pointerEvents = "none";
    try {
      fireEvent.keyDown(document.body, { key: "/" });
      fireEvent.keyDown(document.body, {
        key: "k",
        code: "KeyK",
        ctrlKey: true,
      });
      expect(onOpen).not.toHaveBeenCalled();
    } finally {
      document.body.style.pointerEvents = "";
    }
    fireEvent.keyDown(document.body, { key: "/" });
    fireEvent.keyDown(document.body, { key: "k", code: "KeyK", ctrlKey: true });
    expect(onOpen).toHaveBeenCalledTimes(2);
  });

  it("leaves the rail's Ctrl/⌘+B alone", () => {
    stubPlatform("Win32");
    const onOpen = vi.fn();
    render(<Probe onOpen={onOpen} />);
    fireEvent.keyDown(document.body, { key: "b", code: "KeyB", ctrlKey: true });
    fireEvent.keyDown(document.body, { key: "b", code: "KeyB", metaKey: true });
    expect(onOpen).not.toHaveBeenCalled();
  });
});

describe("tooltip and key names", () => {
  it("names the platform's modifier", () => {
    expect(searchTooltip(true)).toBe("Search ⌘K or /");
    expect(searchTooltip(false)).toBe("Search Ctrl+K or /");
    expect(searchKeyShortcuts(true)).toBe("Meta+K /");
    expect(searchKeyShortcuts(false)).toBe("Control+K /");
  });

  it("isEditableTarget is false for non-elements", () => {
    expect(isEditableTarget(null)).toBe(false);
    expect(isEditableTarget(window)).toBe(false);
  });
});
