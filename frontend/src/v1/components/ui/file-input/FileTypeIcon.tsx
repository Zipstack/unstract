import { cn } from "@v1/lib/cn";
import { ACTION_ICONS } from "@v1/lib/icons";
import {
  File,
  FileArchive,
  FileBraces,
  FileImage,
  FileSpreadsheet,
  type LucideIcon,
} from "lucide-react";
import type { JSX } from "react";
import { type FileKind, fileKind } from "./files";

const KIND_ICON: Readonly<Record<FileKind, LucideIcon>> = {
  document: ACTION_ICONS.document,
  image: FileImage,
  spreadsheet: FileSpreadsheet,
  archive: FileArchive,
  data: FileBraces,
  other: File,
};

export type FileTypeIconProps = Readonly<{
  name: string;
  type?: string;
  className?: string;
}>;

/** A 32px tile with the glyph for the file's kind; decorative. */
export function FileTypeIcon({
  name,
  type,
  className,
}: FileTypeIconProps): JSX.Element {
  const kind = fileKind(name, type);
  const Icon = KIND_ICON[kind];
  return (
    <span
      aria-hidden
      data-slot="file-type-icon"
      data-kind={kind}
      className={cn(
        "ui:flex ui:size-8 ui:shrink-0 ui:items-center ui:justify-center ui:rounded-md ui:bg-muted ui:text-muted-foreground",
        className,
      )}
    >
      <Icon className="ui:size-4" />
    </span>
  );
}
