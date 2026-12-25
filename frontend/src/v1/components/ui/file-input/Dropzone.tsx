import { cn } from "@v1/lib/cn";
import { ACTION_ICONS } from "@v1/lib/icons";
import {
  type ChangeEvent,
  type DragEvent,
  type JSX,
  type ReactNode,
  type Ref,
  useId,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import { type FileLimits, partitionFiles, type RejectedFile } from "./files";

export type DropzoneHandle = Readonly<{ open: () => void }>;

export type DropzoneProps = FileLimits &
  Readonly<{
    /**
     * Called once per pick or drop. Rejected files carry a code and a
     * sentence; show them in the queue as `rejected` rows.
     */
    onFiles: (accepted: File[], rejected: RejectedFile[]) => void;
    /** The prompt, and the zone's accessible name. */
    label?: ReactNode;
    /** The line under the prompt: allowed types and the size limit. */
    description?: ReactNode;
    /** Refuses picks and drops and shows this in place of the description. */
    disabledReason?: string | null;
    ref?: Ref<DropzoneHandle>;
    className?: string;
    /** On the zone; the hidden input gets `<id>-input`. */
    "data-testid"?: string;
  }>;

const UploadIcon = ACTION_ICONS.upload;

/** The dropped folders; `files` lists each one as if it were a file. */
function droppedFolders(transfer: DataTransfer): ReadonlySet<File> {
  // The items that are files, in the order of `files`.
  const entries = Array.from(transfer.items ?? [])
    .filter((item) => item.kind === "file")
    .map((item) => item.webkitGetAsEntry());
  return new Set(
    Array.from(transfer.files).filter((_, at) => entries[at]?.isDirectory),
  );
}

/**
 * A dashed drop zone that is also the button opening the file picker, so
 * keyboard users pick files with Enter or Space. It validates against
 * `accept`, `maxSize` and `multiple`, then hands both lists to `onFiles`.
 */
export function Dropzone({
  onFiles,
  accept,
  maxSize,
  multiple = true,
  label = "Drag & drop files here, or browse",
  description,
  disabledReason,
  ref,
  className,
  "data-testid": testId,
}: DropzoneProps): JSX.Element {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [over, setOver] = useState(false);
  const labelId = useId();
  const descriptionId = useId();
  const disabled = Boolean(disabledReason);
  const caption = disabledReason || description;
  // The icon and prompt fade while disabled; the reason stays readable.
  const dimmed = disabled && "ui:opacity-60";

  const open = () => {
    if (!disabled) {
      inputRef.current?.click();
    }
  };
  useImperativeHandle(ref, () => ({ open }));

  const take = (files: File[], folders: ReadonlySet<File> = new Set()) => {
    if (disabled || files.length === 0) {
      return;
    }
    const { accepted, rejected } = partitionFiles(
      files.filter((file) => !folders.has(file)),
      { accept, maxSize, multiple },
    );
    const refused = Array.from(folders, (file) => ({
      file,
      code: "folder" as const,
      reason: `${file.name} is a folder. Add the files inside it instead.`,
    }));
    onFiles([...accepted], [...refused, ...rejected]);
  };

  const onDragOver = (event: DragEvent<HTMLButtonElement>) => {
    // Prevented even while disabled: a drop only arrives after a prevented
    // dragover, and without one the browser opens the file in the tab.
    event.preventDefault();
    if (disabled) {
      // No copy cursor over a zone that refuses the drop.
      event.dataTransfer.dropEffect = "none";
    }
    setOver(!disabled);
  };
  const onDragLeave = (event: DragEvent<HTMLButtonElement>) => {
    // Moving onto the icon or the text fires a leave that is still inside.
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setOver(false);
    }
  };
  const onDrop = (event: DragEvent<HTMLButtonElement>) => {
    // Always prevented, so a refused drop never opens the file in the tab.
    event.preventDefault();
    setOver(false);
    take(
      Array.from(event.dataTransfer.files),
      droppedFolders(event.dataTransfer),
    );
  };
  const onChange = (event: ChangeEvent<HTMLInputElement>) => {
    take(Array.from(event.target.files ?? []));
    // The same file can be picked again after a refusal or a removal.
    event.target.value = "";
  };

  return (
    <div
      data-slot="dropzone"
      data-over={over || undefined}
      data-disabled={disabled || undefined}
      className={cn(
        "ui:rounded-lg ui:border ui:border-dashed ui:border-border ui:bg-muted ui:transition-colors ui:motion-reduce:transition-none ui:data-over:border-primary ui:data-over:bg-primary-muted",
        className,
      )}
    >
      <button
        type="button"
        // aria-disabled, not disabled: a disabled button gets no drop events,
        // and the browser would then open a dropped file in place of the page.
        aria-disabled={disabled || undefined}
        aria-labelledby={labelId}
        aria-describedby={caption ? descriptionId : undefined}
        data-testid={testId}
        onClick={open}
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        className="ui:flex ui:w-full ui:cursor-pointer ui:flex-col ui:items-center ui:gap-1.5 ui:rounded-lg ui:border-0 ui:bg-transparent ui:px-6 ui:py-5 ui:text-center ui:focus-visible:focus-ring ui:aria-disabled:cursor-not-allowed"
      >
        <span
          className={cn(
            "ui:flex ui:size-10 ui:items-center ui:justify-center ui:rounded-xl ui:bg-primary-muted ui:text-muted-foreground",
            dimmed,
          )}
        >
          <UploadIcon aria-hidden className="ui:size-4.5" />
        </span>
        <span
          id={labelId}
          className={cn(
            "ui:text-body-small ui:font-medium ui:text-foreground",
            dimmed,
          )}
        >
          {label}
        </span>
        {caption ? (
          <span
            id={descriptionId}
            className="ui:text-caption ui:text-muted-foreground"
          >
            {caption}
          </span>
        ) : null}
      </button>
      <input
        ref={inputRef}
        type="file"
        hidden
        tabIndex={-1}
        multiple={multiple}
        accept={accept}
        aria-labelledby={labelId}
        data-testid={testId ? `${testId}-input` : undefined}
        onChange={onChange}
      />
    </div>
  );
}
