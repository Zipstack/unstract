/* SheetJS 0.20.3's reading of an XML tag's attributes, for the checks that mirror it. */

/** SheetJS's `attregexg`. */
const ATTRIBUTE =
  /\s([^"\s?>/]+)\s*=\s*((?:")([^"]*)(?:")|(?:')([^']*)(?:')|([^'">\s]+))/g;

/** A tag's attributes, keyed and sliced as SheetJS's `parsexmltag` does. */
export function attributes(tag: string): Record<string, string> {
  const out: Record<string, string> = {};
  if (tag.search(/[ \n\r]/) === -1) {
    return out;
  }
  for (const [found] of tag.matchAll(ATTRIBUTE)) {
    const text = found.slice(1);
    let equals = text.indexOf("=");
    if (equals === -1) {
      equals = text.length;
    }
    let name = text.slice(0, equals).trim();
    while (text.charCodeAt(equals + 1) === 32) {
      equals += 1;
    }
    const mark = text.charCodeAt(equals + 1);
    const quoted = mark === 34 || mark === 39 ? 1 : 0;
    const value = text.slice(equals + 1 + quoted, text.length - quoted);
    const colon = name.indexOf(":");
    if (colon === -1) {
      if (name.indexOf("_") > 0) {
        name = name.slice(0, name.indexOf("_"));
      }
    } else {
      const prefix = name.slice(0, colon);
      const key = (prefix === "xmlns" ? "xmlns" : "") + name.slice(colon + 1);
      if (out[key] && prefix.endsWith("ext")) {
        continue;
      }
      name = key;
    }
    out[name] = value;
    out[name.toLowerCase()] = value;
  }
  return out;
}
