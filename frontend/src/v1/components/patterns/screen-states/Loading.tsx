import {
  Skeleton,
  SkeletonTableRows,
  SkeletonText,
} from "@v1/components/ui/feedback";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import type { JSX } from "react";

/*
 * The three loading layouts a screen needs, all from the section 8 bar recipe
 * in Skeleton (muted bars, heights 12 then 10, widths 100%, 78%, 46%). Each
 * is one status region named by `label`, and never holds a spinner.
 */

type LoadingProps = Readonly<{
  /** What is loading, read by screen readers ("Loading projects"). */
  label?: string;
}>;

export type LoadingTableProps = LoadingProps &
  Readonly<{ rows?: number; columns?: number }>;

/** A list or table's rows while its first page loads. */
export function LoadingTable({
  label,
  rows,
  columns,
}: LoadingTableProps): JSX.Element {
  return (
    <div data-slot="loading-table" data-testid={STATE_TEST_IDS.loading}>
      <Skeleton label={label}>
        <SkeletonTableRows rows={rows} columns={columns} />
      </Skeleton>
    </div>
  );
}

export type LoadingCardsProps = LoadingProps & Readonly<{ cards?: number }>;

/** A grid of cards while it loads; each card is three text bars. */
export function LoadingCards({
  label,
  cards = 6,
}: LoadingCardsProps): JSX.Element {
  return (
    <div data-slot="loading-cards" data-testid={STATE_TEST_IDS.loading}>
      <Skeleton
        label={label}
        className="ui:grid ui:grid-cols-1 ui:gap-4 ui:md:grid-cols-2 ui:xl:grid-cols-3"
      >
        {Array.from({ length: cards }, (_, i) => (
          <div
            // biome-ignore lint/suspicious/noArrayIndexKey: static placeholder cards.
            key={i}
            className="ui:rounded-lg ui:border ui:border-border ui:bg-card ui:p-4"
          >
            <SkeletonText />
          </div>
        ))}
      </Skeleton>
    </div>
  );
}

export type LoadingDetailProps = LoadingProps & Readonly<{ sections?: number }>;

/** A detail panel or a single section: groups of text bars. */
export function LoadingDetail({
  label,
  sections = 1,
}: LoadingDetailProps): JSX.Element {
  return (
    <div data-slot="loading-detail" data-testid={STATE_TEST_IDS.loading}>
      <Skeleton label={label} className="ui:gap-6">
        {Array.from({ length: sections }, (_, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: static placeholder sections.
          <SkeletonText key={i} />
        ))}
      </Skeleton>
    </div>
  );
}
