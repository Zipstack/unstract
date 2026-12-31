import cronstrue from "cronstrue";

/** What a cron expression means, in words; null when it does not parse. */
export function describeCron(cron: string): string | null {
  try {
    return cronstrue.toString(cron, { throwExceptionOnParseError: true });
  } catch {
    return null;
  }
}

/** Matches up to the last clock time in the words. */
const LAST_TIME = /^.*\d [AP]M/;

/**
 * As `describeCron`, with "UTC" after the last clock time ("At 06:53 AM
 * UTC"), since the backend runs every schedule in UTC.
 */
export function describeSchedule(cron: string): string | null {
  return describeCron(cron)?.replace(LAST_TIME, "$& UTC") ?? null;
}
