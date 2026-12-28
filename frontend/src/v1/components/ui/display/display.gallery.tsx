import type { ReactElement } from "react";
import { Avatar } from "./Avatar";
import { AvatarGroup, type AvatarGroupPerson } from "./AvatarGroup";
import { BADGE_VARIANTS, Badge } from "./Badge";
import { Chip } from "./Chip";
import { RunHistoryBar, type RunHistoryRun } from "./RunHistoryBar";
import { STATUS_TONES, StatusChip, type StatusTone } from "./StatusChip";

/*
 * Every variant and state of the data display components, for the component
 * gallery. markup.test.tsx renders each one, snapshots its markup and runs
 * the accessibility scan on it in Light, Dark and Unstract.
 */

export type GalleryEntry = Readonly<{ name: string; element: ReactElement }>;

const noop = (): void => undefined;

const TONE_LABEL: Record<StatusTone, string> = {
  done: "Connected",
  waiting: "Partial",
  failed: "Failed",
  "not-started": "Not started",
};

/** Oldest first; every workflow execution status, plus an unknown one. */
const RUNS: readonly RunHistoryRun[] = [
  { id: "r1", status: "COMPLETED", at: "28 Nov 09:12" },
  { id: "r2", status: "ERROR", at: "28 Nov 11:40" },
  { id: "r3", status: "PARTIAL_SUCCESS", at: "29 Nov 08:05" },
  { id: "r4", status: "EXECUTING", at: "29 Nov 14:22" },
  { id: "r5", status: "PENDING", at: "30 Nov 07:58" },
  { id: "r6", status: "STOPPED", at: "30 Nov 09:01" },
  { id: "r7", status: "ARCHIVED", at: "30 Nov 09:30" },
];

const PEOPLE: readonly AvatarGroupPerson[] = [
  { id: "p1", name: "Ritwik Gupta" },
  { id: "p2", name: "Milan Shah" },
  { id: "p3", name: "Vikash" },
  { id: "p4", name: "Deepak Rao" },
  { id: "p5", name: "Jaya Iyer" },
  { id: "p6", name: "Arun Kumar" },
];

export const DISPLAY_GALLERY: readonly GalleryEntry[] = [
  ...BADGE_VARIANTS.map((variant) => ({
    name: `badge ${variant}`,
    element: (
      <Badge variant={variant}>{variant === "count" ? 12 : "PDF"}</Badge>
    ),
  })),
  ...STATUS_TONES.map((tone) => ({
    name: `status chip ${tone}`,
    element: <StatusChip tone={tone}>{TONE_LABEL[tone]}</StatusChip>,
  })),
  { name: "chip", element: <Chip label="invoices" /> },
  {
    name: "chip removable",
    element: <Chip label="invoices" onRemove={noop} />,
  },
  {
    name: "chip disabled",
    element: <Chip label="invoices" onRemove={noop} disabled />,
  },
  {
    name: "run history bar, last five of seven",
    element: <RunHistoryBar runs={RUNS} onSelect={noop} />,
  },
  {
    name: "run history bar, every status",
    element: <RunHistoryBar runs={RUNS.slice(0, 5)} onSelect={noop} />,
  },
  {
    name: "run history bar, two runs",
    element: <RunHistoryBar runs={RUNS.slice(0, 2)} onSelect={noop} />,
  },
  {
    name: "run history bar, stopped and unknown",
    element: <RunHistoryBar runs={RUNS.slice(5)} onSelect={noop} />,
  },
  {
    name: "run history bar, not selectable",
    element: <RunHistoryBar runs={RUNS.slice(0, 3)} />,
  },
  { name: "run history bar, empty", element: <RunHistoryBar runs={[]} /> },
  { name: "avatar md", element: <Avatar name="Ritwik Gupta" /> },
  { name: "avatar xs", element: <Avatar name="Ritwik Gupta" size="xs" /> },
  { name: "avatar sm", element: <Avatar name="Ritwik Gupta" size="sm" /> },
  { name: "avatar lg", element: <Avatar name="Ritwik Gupta" size="lg" /> },
  {
    name: "avatar tone primary, one letter",
    element: (
      <Avatar name="Ritwik Gupta" tone="primary" initials="R" shape="square" />
    ),
  },
  {
    name: "avatar tone primary-muted",
    element: <Avatar name="Zipstack Inc" tone="primary-muted" size="lg" />,
  },
  {
    name: "avatar decorative",
    element: <Avatar name="Ritwik Gupta" decorative />,
  },
  {
    name: "avatar square",
    element: <Avatar name="Zipstack Inc" shape="square" />,
  },
  {
    name: "avatar with image",
    element: <Avatar name="Milan Shah" src="/avatar.png" />,
  },
  {
    name: "avatar group with overflow",
    element: <AvatarGroup people={PEOPLE} max={3} />,
  },
  {
    name: "avatar group xs, no overflow",
    element: <AvatarGroup people={PEOPLE.slice(0, 3)} size="xs" />,
  },
  {
    name: "avatar group square",
    element: <AvatarGroup people={PEOPLE} shape="square" max={4} />,
  },
];
