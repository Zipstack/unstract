import type { ReactElement } from "react";
import { Dropzone } from "./Dropzone";
import { FileRow, type FileRowStatus } from "./FileRow";
import type { FileQueueItem } from "./files";
import { MultiFileQueue } from "./MultiFileQueue";
import { UploadProgressRow } from "./UploadProgressRow";

/*
 * Every variant and state of the file inputs, for the component gallery.
 * markup.test.tsx renders each one, snapshots its markup and runs the
 * accessibility scan on it in Light, Dark and Unstract.
 */

export type GalleryEntry = Readonly<{ name: string; element: ReactElement }>;

const noop = (): void => undefined;
const MB = 1024 * 1024;
const CAPTION = "Supports PDF · up to 200 MB";

const ROW_STATES: readonly {
  status: FileRowStatus;
  error?: string;
}[] = [
  { status: "queued" },
  { status: "done" },
  { status: "failed", error: "The upload stopped. Try again." },
  { status: "rejected", error: "notes.txt is not a supported type." },
];

const KIND_SAMPLES = [
  { name: "contract.pdf", size: 412 * 1024 },
  { name: "receipt.png", size: 96 * 1024, type: "image/png" },
  { name: "ledger.xlsx", size: 1.4 * MB },
  { name: "statements.zip", size: 18 * MB },
  { name: "schema.json", size: 3 * 1024 },
  { name: "README", size: 812 },
] as const;

const QUEUE: readonly FileQueueItem[] = [
  { id: "1", name: "invoice-0142.pdf", size: 2.1 * MB, status: "done" },
  {
    id: "2",
    name: "invoice-0143.pdf",
    size: 3.4 * MB,
    status: "uploading",
    progress: 64,
  },
  { id: "3", name: "invoice-0144.pdf", size: 1.2 * MB, status: "queued" },
  {
    id: "4",
    name: "invoice-0145.pdf",
    size: 0.8 * MB,
    status: "failed",
    error: "The server did not answer.",
  },
  {
    id: "5",
    name: "scan-large.pdf",
    size: 240 * MB,
    status: "rejected",
    error: "scan-large.pdf is larger than 200 MB.",
  },
];

export const FILE_INPUT_GALLERY: readonly GalleryEntry[] = [
  {
    name: "dropzone",
    element: <Dropzone onFiles={noop} accept=".pdf" description={CAPTION} />,
  },
  {
    name: "dropzone without caption",
    element: <Dropzone onFiles={noop} />,
  },
  {
    name: "dropzone single file",
    element: (
      <Dropzone
        onFiles={noop}
        multiple={false}
        label="Drag & drop a file here, or browse"
        description="One PDF, up to 20 MB"
      />
    ),
  },
  {
    name: "dropzone disabled",
    element: (
      <Dropzone
        onFiles={noop}
        description={CAPTION}
        disabledReason="Add an LLM profile before uploading a document"
      />
    ),
  },
  ...ROW_STATES.map(({ status, error }) => ({
    name: `file row ${status}`,
    element: (
      <FileRow
        name="contract.pdf"
        size={412 * 1024}
        status={status}
        error={error}
        onRetry={noop}
        onRemove={noop}
      />
    ),
  })),
  {
    name: "file row types",
    element: (
      <div className="ui:flex ui:flex-col ui:gap-2">
        {KIND_SAMPLES.map((sample) => (
          <FileRow key={sample.name} {...sample} status="done" />
        ))}
      </div>
    ),
  },
  {
    name: "upload progress row",
    element: (
      <UploadProgressRow
        name="contract.pdf"
        size={3.4 * MB}
        progress={42}
        onCancel={noop}
      />
    ),
  },
  {
    name: "upload progress row indeterminate",
    element: <UploadProgressRow name="contract.pdf" size={3.4 * MB} />,
  },
  {
    name: "multi-file queue",
    element: (
      <MultiFileQueue
        aria-label="Uploads"
        items={QUEUE}
        onRetry={noop}
        onRemove={noop}
      />
    ),
  },
];
