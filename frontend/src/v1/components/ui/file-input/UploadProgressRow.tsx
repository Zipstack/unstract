import { IconButton } from "@v1/components/ui/button";
import { ProgressBar } from "@v1/components/ui/feedback";
import { cn } from "@v1/lib/cn";
import { ACTION_ICONS } from "@v1/lib/icons";
import type { JSX } from "react";
import { FILE_ROW_CLASS } from "./FileRow";
import { FileTypeIcon } from "./FileTypeIcon";
import { formatFileSize } from "./files";

export type UploadProgressRowProps = Readonly<{
  name: string;
  /** Bytes. */
  size: number;
  /** MIME type, when known. */
  type?: string;
  /** 0 to 100; leave it out (or null) while the total is unknown. */
  progress?: number | null;
  /** Shows Cancel. */
  onCancel?: () => void;
  className?: string;
}>;

const percent = (progress: number) =>
  Math.round(Math.min(Math.max(progress, 0), 100));

/** A file on its way up: name, a progress bar and a percentage, with Cancel. */
export function UploadProgressRow({
  name,
  size,
  type,
  progress = null,
  onCancel,
  className,
}: UploadProgressRowProps): JSX.Element {
  const known = progress !== null && Number.isFinite(progress);
  return (
    <div
      data-slot="upload-progress-row"
      data-status="uploading"
      className={cn(FILE_ROW_CLASS, className)}
    >
      <FileTypeIcon name={name} type={type} />
      <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col ui:gap-1.5">
        <div className="ui:flex ui:items-baseline ui:justify-between ui:gap-2">
          <span
            title={name}
            className="ui:truncate ui:text-body-small ui:font-medium ui:text-foreground"
          >
            {name}
          </span>
          <span className="ui:shrink-0 ui:text-caption ui:text-muted-foreground ui:tabular-nums">
            {known
              ? `${percent(progress)}% · ${formatFileSize(size)}`
              : formatFileSize(size)}
          </span>
        </div>
        <ProgressBar
          aria-label={`Uploading ${name}`}
          value={known ? progress : null}
        />
      </div>
      {onCancel ? (
        <IconButton
          size="sm"
          icon={ACTION_ICONS.close}
          aria-label={`Cancel ${name}`}
          onClick={() => onCancel()}
        />
      ) : null}
    </div>
  );
}
