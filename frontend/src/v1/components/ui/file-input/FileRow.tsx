import { IconButton } from "@v1/components/ui/button";
import { StatusChip, type StatusTone } from "@v1/components/ui/display";
import { cn } from "@v1/lib/cn";
import { ACTION_ICONS } from "@v1/lib/icons";
import type { JSX } from "react";
import { FileTypeIcon } from "./FileTypeIcon";
import { type FileStatus, formatFileSize, STATUS_TEXT } from "./files";

/** A row that is not uploading; an uploading file is an `UploadProgressRow`. */
export type FileRowStatus = Exclude<FileStatus, "uploading">;

export type FileRowProps = Readonly<{
  name: string;
  /** Bytes. */
  size: number;
  /** MIME type, when known. */
  type?: string;
  status: FileRowStatus;
  /** Why it failed or was not accepted; shown under the size. */
  error?: string;
  /** Shows Retry on a failed row. */
  onRetry?: () => void;
  /** Shows Remove. */
  onRemove?: () => void;
  className?: string;
}>;

const TONE: Readonly<Record<FileRowStatus, StatusTone>> = {
  queued: "not-started",
  done: "done",
  failed: "failed",
  rejected: "failed",
};

/** The shared frame of a file row and an upload progress row. */
export const FILE_ROW_CLASS =
  "ui:flex ui:items-center ui:gap-3 ui:rounded-md ui:border ui:border-border ui:bg-card ui:px-3 ui:py-2";

/** One file: its type icon, name, size and status, with Retry and Remove. */
export function FileRow({
  name,
  size,
  type,
  status,
  error,
  onRetry,
  onRemove,
  className,
}: FileRowProps): JSX.Element {
  const showError =
    Boolean(error) && (status === "failed" || status === "rejected");
  return (
    <div
      data-slot="file-row"
      data-status={status}
      className={cn(FILE_ROW_CLASS, className)}
    >
      <FileTypeIcon name={name} type={type} />
      <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col">
        <span
          title={name}
          className="ui:truncate ui:text-body-small ui:font-medium ui:text-foreground"
        >
          {name}
        </span>
        <span className="ui:text-caption ui:text-muted-foreground">
          {formatFileSize(size)}
        </span>
        {showError ? (
          <span className="ui:text-caption ui:wrap-anywhere ui:text-muted-foreground">
            {error}
          </span>
        ) : null}
      </div>
      <StatusChip tone={TONE[status]}>{STATUS_TEXT[status]}</StatusChip>
      {status === "failed" && onRetry ? (
        <IconButton
          size="sm"
          icon={ACTION_ICONS.refresh}
          aria-label={`Retry ${name}`}
          onClick={() => onRetry()}
        />
      ) : null}
      {onRemove ? (
        <IconButton
          size="sm"
          icon={ACTION_ICONS.close}
          aria-label={`Remove ${name}`}
          onClick={() => onRemove()}
        />
      ) : null}
    </div>
  );
}
