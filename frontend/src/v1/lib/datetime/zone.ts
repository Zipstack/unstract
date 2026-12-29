// Each locale names only its own zones ("IST" in en-IN) and gives an offset for the rest.
const LOCALES = ["en-US", "en-IN", "en-GB", "en-AU"] as const;
const OFFSET = /^GMT[+-]/;

const formatters = new Map<string, Intl.DateTimeFormat>();

function shortName(locale: string, date: Date, timeZone?: string): string {
  const key = `${locale}|${timeZone ?? ""}`;
  let formatter = formatters.get(key);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat(locale, {
      timeZone,
      timeZoneName: "short",
    });
    formatters.set(key, formatter);
  }
  const parts = formatter.formatToParts(date);
  return parts.find((part) => part.type === "timeZoneName")?.value ?? "";
}

/** The zone's short name at that time ("IST", "EDT"), or its offset ("GMT+8"). */
export function zoneName(date: Date, timeZone?: string): string {
  const names = LOCALES.map((locale) => shortName(locale, date, timeZone));
  return names.find((name) => !OFFSET.test(name)) ?? names[0];
}
