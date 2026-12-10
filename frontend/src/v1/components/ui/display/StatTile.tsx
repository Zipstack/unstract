import { cn } from "@v1/lib/cn";
import { ArrowDown, ArrowUp, type LucideIcon, Minus } from "lucide-react";
import type { JSX, ReactNode } from "react";

export type StatDelta = Readonly<{
  /** The change as shown, e.g. "12.4%". */
  value: string;
  direction: "up" | "down" | "flat";
  /** Which direction is good news. Without it the delta stays neutral. */
  good?: "up" | "down";
}>;

export type StatTileProps = Readonly<{
  label: string;
  value: ReactNode;
  delta?: StatDelta;
  /** A line under the value, e.g. "vs last 7 days". */
  caption?: ReactNode;
  className?: string;
}>;

const DELTA: Readonly<
  Record<StatDelta["direction"], { icon: LucideIcon; spoken: string }>
> = {
  up: { icon: ArrowUp, spoken: "Up" },
  down: { icon: ArrowDown, spoken: "Down" },
  flat: { icon: Minus, spoken: "No change," },
};

function deltaTone({ direction, good }: StatDelta): string {
  if (!good || direction === "flat") {
    return "ui:text-muted-foreground";
  }
  return direction === good ? "ui:text-success" : "ui:text-destructive";
}

/** One metric: label, value, an optional change against a period, caption. */
export function StatTile({
  label,
  value,
  delta,
  caption,
  className,
}: StatTileProps): JSX.Element {
  const Icon = delta ? DELTA[delta.direction].icon : null;
  return (
    <div
      data-slot="stat-tile"
      className={cn(
        "ui:flex ui:min-w-0 ui:flex-col ui:gap-0.5 ui:rounded-md ui:border ui:border-border ui:bg-card ui:p-3 ui:text-card-foreground",
        className,
      )}
    >
      <div className="ui:text-caption ui:text-muted-foreground">{label}</div>
      <div className="ui:text-page-title ui:tabular-nums">{value}</div>
      {delta && Icon ? (
        <div
          data-slot="stat-tile-delta"
          data-direction={delta.direction}
          className={cn(
            "ui:flex ui:items-center ui:gap-1 ui:text-caption ui:font-medium ui:text-foreground ui:tabular-nums",
          )}
        >
          {/* Only the arrow takes the tone: destructive text on a Dark card is under 4.5:1. */}
          <Icon
            aria-hidden
            className={cn("ui:size-3 ui:shrink-0", deltaTone(delta))}
          />
          <span>
            <span className="ui:sr-only">{`${DELTA[delta.direction].spoken} `}</span>
            {delta.value}
          </span>
        </div>
      ) : null}
      {caption ? (
        <div className="ui:text-caption ui:text-muted-foreground">
          {caption}
        </div>
      ) : null}
    </div>
  );
}
