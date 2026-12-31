import { formatRelative } from "@v1/lib/datetime";
import { type JSX, useEffect, useState } from "react";
import { TimeElement, type TimeProps } from "./DateTime";

const TICK_MS = 60_000;

export type RelativeTimeProps = TimeProps &
  Readonly<{
    /** "1h ago" instead of "1 hour ago". */
    short?: boolean;
  }>;

/** "2 minutes ago", kept current every minute; the date after 7 days. */
export function RelativeTime({
  value,
  short,
  ...props
}: RelativeTimeProps): JSX.Element {
  const [, tick] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => tick((count) => count + 1), TICK_MS);
    return () => clearInterval(timer);
  }, []);
  return (
    <TimeElement data-slot="relative-time" value={value} {...props}>
      {formatRelative(value, { short })}
    </TimeElement>
  );
}
