// Public API; the gallery (`./file-input.gallery`) is imported directly, not from here.
export {
  Dropzone,
  type DropzoneHandle,
  type DropzoneProps,
} from "./Dropzone";
export { FileRow, type FileRowProps, type FileRowStatus } from "./FileRow";
export { FileTypeIcon, type FileTypeIconProps } from "./FileTypeIcon";
export {
  type FileKind,
  type FileLimits,
  type FilePartition,
  type FileQueueItem,
  type FileStatus,
  fileKind,
  formatFileSize,
  matchesAccept,
  partitionFiles,
  queueSummary,
  type RejectedFile,
  type RejectionCode,
} from "./files";
export { MultiFileQueue, type MultiFileQueueProps } from "./MultiFileQueue";
export {
  UploadProgressRow,
  type UploadProgressRowProps,
} from "./UploadProgressRow";
