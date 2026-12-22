import { createEvent, fireEvent, screen } from "@testing-library/react";
import { renderV1 } from "@v1/test";
import { createRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { Dropzone, type DropzoneHandle } from "./Dropzone";

const pdf = (name = "report.pdf", size = 10) =>
  new File([new Uint8Array(size)], name, { type: "application/pdf" });

/** Stubs the native picker: happy-dom has no file dialog to open. */
const spyPicker = () =>
  vi
    .spyOn(HTMLInputElement.prototype, "click")
    .mockImplementation(() => undefined);

const zone = () =>
  screen.getByRole("button", { name: "Drag & drop files here, or browse" });
const frame = () => zone().closest("[data-slot=dropzone]");
/** The tile around the upload glyph. */
const iconTile = () => zone().querySelector("svg")?.parentElement ?? null;
/** The element's opacity classes, any variant included. */
const fades = (element: Element | null) =>
  Array.from(element?.classList ?? []).filter((name) =>
    name.includes("opacity"),
  );

/**
 * Fires a dragover and returns it, to read `dropEffect` afterwards. The
 * transfer starts at "copy", as an OS file drag does; happy-dom's own
 * DataTransfer starts at "none" and would hide whether the zone set it.
 */
const dragOver = (): DragEvent => {
  const event = createEvent.dragOver(zone()) as DragEvent;
  Object.defineProperty(event, "dataTransfer", {
    value: { files: [], dropEffect: "copy" },
  });
  fireEvent(zone(), event);
  return event;
};

describe("Dropzone keyboard and picker", () => {
  it("is reached with Tab and opens the picker on Enter and on Space", async () => {
    const picker = spyPicker();
    const { user } = renderV1(<Dropzone onFiles={vi.fn()} />);
    await user.tab();
    expect(zone()).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(picker).toHaveBeenCalledTimes(1);
    await user.keyboard(" ");
    expect(picker).toHaveBeenCalledTimes(2);
  });

  it("opens the picker on click and through its handle", async () => {
    const picker = spyPicker();
    const ref = createRef<DropzoneHandle>();
    const { user } = renderV1(<Dropzone onFiles={vi.fn()} ref={ref} />);
    await user.click(zone());
    expect(picker).toHaveBeenCalledTimes(1);
    ref.current?.open();
    expect(picker).toHaveBeenCalledTimes(2);
  });

  it("is described by its caption", () => {
    renderV1(
      <Dropzone onFiles={vi.fn()} description="Supports PDF · up to 200 MB" />,
    );
    expect(zone()).toHaveAccessibleDescription("Supports PDF · up to 200 MB");
  });

  it("passes picked files on and clears the input so a file can be picked again", async () => {
    const onFiles = vi.fn();
    const { user } = renderV1(
      <Dropzone onFiles={onFiles} accept=".pdf" data-testid="docs" />,
    );
    const input = screen.getByTestId("docs-input") as HTMLInputElement;
    const file = pdf();
    await user.upload(input, file);
    expect(onFiles).toHaveBeenCalledWith([file], []);
    expect(input.value).toBe("");
    expect(input).toHaveAttribute("accept", ".pdf");
    expect(input).toHaveAttribute("multiple");
    expect(screen.getByTestId("docs")).toBe(zone());
  });
});

describe("Dropzone drop", () => {
  it("adds dropped files", () => {
    const onFiles = vi.fn();
    renderV1(<Dropzone onFiles={onFiles} />);
    const files = [pdf("a.pdf"), pdf("b.pdf")];
    fireEvent.drop(zone(), { dataTransfer: { files } });
    expect(onFiles).toHaveBeenCalledWith(files, []);
  });

  it("rejects a file of another type or over the size limit, per file", () => {
    const onFiles = vi.fn();
    renderV1(<Dropzone onFiles={onFiles} accept=".pdf" maxSize={1024} />);
    const ok = pdf("ok.pdf");
    const txt = new File(["x"], "notes.txt", { type: "text/plain" });
    const big = pdf("big.pdf", 4096);
    fireEvent.drop(zone(), { dataTransfer: { files: [ok, txt, big] } });
    expect(onFiles).toHaveBeenCalledWith(
      [ok],
      [
        expect.objectContaining({ file: txt, code: "type" }),
        expect.objectContaining({ file: big, code: "size" }),
      ],
    );
  });

  it("marks itself while a file is dragged over it", () => {
    renderV1(<Dropzone onFiles={vi.fn()} />);
    fireEvent.dragOver(zone(), { dataTransfer: { files: [] } });
    expect(frame()).toHaveAttribute("data-over");
    fireEvent.dragLeave(zone());
    expect(frame()).not.toHaveAttribute("data-over");
  });

  it("stays marked while the file moves between the icon and the text", () => {
    renderV1(<Dropzone onFiles={vi.fn()} />);
    fireEvent.dragOver(zone(), { dataTransfer: { files: [] } });
    const icon = iconTile() as HTMLElement;
    // happy-dom drops relatedTarget from a drag event's init.
    const leave = createEvent.dragLeave(icon);
    Object.defineProperty(leave, "relatedTarget", {
      value: screen.getByText("Drag & drop files here, or browse"),
    });
    fireEvent(icon, leave);
    expect(frame()).toHaveAttribute("data-over");
  });

  it("prevents dragover, so the browser delivers the drop to it", () => {
    renderV1(<Dropzone onFiles={vi.fn()} />);
    const event = dragOver();
    expect(event.defaultPrevented).toBe(true);
    expect(event.dataTransfer?.dropEffect).toBe("copy");
  });

  it("clears the mark on drop, where no dragleave follows", () => {
    renderV1(<Dropzone onFiles={vi.fn()} />);
    fireEvent.dragOver(zone(), { dataTransfer: { files: [] } });
    expect(frame()).toHaveAttribute("data-over");
    fireEvent.drop(zone(), { dataTransfer: { files: [pdf()] } });
    expect(frame()).not.toHaveAttribute("data-over");
  });

  it.each([
    undefined,
    ".pdf",
  ])("refuses a dropped folder as a folder, with accept %s", (accept) => {
    const onFiles = vi.fn();
    renderV1(<Dropzone onFiles={onFiles} accept={accept} />);
    const ok = pdf("ok.pdf");
    const folder = new File([], "contracts");
    const entry = (isDirectory: boolean) => ({
      kind: "file",
      webkitGetAsEntry: () => ({ isDirectory }),
    });
    fireEvent.drop(zone(), {
      dataTransfer: {
        files: [folder, ok],
        // Text dragged along has an item but no file.
        items: [{ kind: "string" }, entry(true), entry(false)],
      },
    });
    expect(onFiles).toHaveBeenCalledWith(
      [ok],
      [
        {
          file: folder,
          code: "folder",
          reason: "contracts is a folder. Add the files inside it instead.",
        },
      ],
    );
  });

  it("ignores a drop that carries no files", () => {
    const onFiles = vi.fn();
    renderV1(<Dropzone onFiles={onFiles} />);
    fireEvent.drop(zone(), { dataTransfer: { files: [] } });
    expect(onFiles).not.toHaveBeenCalled();
  });

  it("takes one file when multiple is off", () => {
    const onFiles = vi.fn();
    renderV1(<Dropzone onFiles={onFiles} multiple={false} />);
    const [a, b] = [pdf("a.pdf"), pdf("b.pdf")];
    fireEvent.drop(zone(), { dataTransfer: { files: [a, b] } });
    expect(onFiles).toHaveBeenCalledWith(
      [a],
      [expect.objectContaining({ file: b, code: "count" })],
    );
  });
});

describe("Dropzone while uploads are refused", () => {
  it("says why, stays focusable, and neither opens the picker nor takes a drop", async () => {
    const picker = spyPicker();
    const onFiles = vi.fn();
    const ref = createRef<DropzoneHandle>();
    const { user } = renderV1(
      <Dropzone
        onFiles={onFiles}
        ref={ref}
        description="Supports PDF"
        disabledReason="Add an LLM profile first"
      />,
    );
    expect(zone()).toHaveAttribute("aria-disabled", "true");
    expect(zone()).toHaveAccessibleDescription("Add an LLM profile first");
    await user.tab();
    expect(zone()).toHaveFocus();
    await user.keyboard("{Enter}");
    await user.click(zone());
    ref.current?.open();
    expect(picker).not.toHaveBeenCalled();
    const dropped = fireEvent.drop(zone(), {
      dataTransfer: { files: [pdf()] },
    });
    // Default prevented, so the browser does not open the file in the tab.
    expect(dropped).toBe(false);
    expect(onFiles).not.toHaveBeenCalled();
  });

  it("prevents dragover without lighting up or offering a copy cursor", () => {
    renderV1(
      <Dropzone onFiles={vi.fn()} disabledReason="Add an LLM profile first" />,
    );
    const event = dragOver();
    expect(event.defaultPrevented).toBe(true);
    expect(event.dataTransfer?.dropEffect).toBe("none");
    expect(frame()).not.toHaveAttribute("data-over");
  });

  it("keeps the reason undimmed while the icon and prompt fade", () => {
    renderV1(
      <Dropzone onFiles={vi.fn()} disabledReason="Add an LLM profile first" />,
    );
    expect(fades(frame())).toEqual([]);
    expect(fades(screen.getByText("Add an LLM profile first"))).toEqual([]);
    expect(fades(iconTile())).toEqual(["ui:opacity-60"]);
    expect(
      fades(screen.getByText("Drag & drop files here, or browse")),
    ).toEqual(["ui:opacity-60"]);
  });

  it("fades nothing while enabled", () => {
    renderV1(
      <Dropzone onFiles={vi.fn()} description="Supports PDF · up to 200 MB" />,
    );
    expect(fades(frame())).toEqual([]);
    expect(fades(iconTile())).toEqual([]);
    expect(
      fades(screen.getByText("Drag & drop files here, or browse")),
    ).toEqual([]);
    expect(fades(screen.getByText("Supports PDF · up to 200 MB"))).toEqual([]);
  });
});
