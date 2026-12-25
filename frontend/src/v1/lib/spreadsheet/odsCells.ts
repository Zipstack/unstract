/*
 * Counts the cells an ods's repeat attributes make SheetJS build, before
 * SheetJS reads it. SheetJS expands `number-rows-repeated` x
 * `number-columns-repeated` for each filled cell before its row limit
 * applies, so a few bytes can ask for billions of cells.
 *
 * The count reads content.xml the way SheetJS 0.20.3's ods reader
 * (`parse_content_xml`) does, or the two would see different files: the
 * same byte decoding (`cc2str`, `utf8reada`), comment and doctype stripping
 * (`str_remove_ng`, `remove_doctype`), tag pattern (`xlmlregex`), attribute
 * rules (`parsexmltag`) and cell state. Where SheetJS would skip a cell for
 * a reason the count does not follow (an annotation's text, a state error),
 * the count keeps it: it may count more than SheetJS builds, never fewer.
 * Update this file with SheetJS.
 */
import { MAX_LOAD_ALL_ROWS } from "./limits";

/** Code units decoded before they are joined into a string. */
const CHUNK = 0x8000;

/**
 * UTF-8 as SheetJS's `utf8reada` reads it: no validation, overlong forms
 * kept. Decoded a chunk at a time, so a large file costs about its text.
 */
function sheetjsUtf8(bytes: Uint8Array): string {
  if (bytes.every((byte) => byte < 0x80)) {
    // Plain ASCII reads the same either way.
    return new TextDecoder().decode(bytes);
  }
  const parts: string[] = [];
  // Room for a surrogate pair past the chunk.
  const units = new Uint16Array(CHUNK + 2);
  let count = 0;
  const flush = () => {
    parts.push(
      String.fromCharCode.apply(
        null,
        units.subarray(0, count) as unknown as number[],
      ),
    );
    count = 0;
  };
  let i = 0;
  // Reading past the end gives undefined, which masks to 0, as SheetJS's
  // charCodeAt past the end gives NaN.
  const at = (index: number) => bytes[index] as number;
  while (i < bytes.length) {
    if (count >= CHUNK) {
      flush();
    }
    const c = at(i++);
    if (c < 128) {
      units[count++] = c;
      continue;
    }
    const d = at(i++);
    if (c > 191 && c < 224) {
      units[count++] = ((c & 31) << 6) | (d & 63);
      continue;
    }
    const e = at(i++);
    if (c < 240) {
      units[count++] = ((c & 15) << 12) | ((d & 63) << 6) | (e & 63);
      continue;
    }
    const f = at(i++);
    const w =
      (((c & 7) << 18) | ((d & 63) << 12) | ((e & 63) << 6) | (f & 63)) - 65536;
    units[count++] = 0xd800 + ((w >>> 10) & 1023);
    units[count++] = 0xdc00 + (w & 1023);
  }
  flush();
  return parts.join("");
}

/**
 * content.xml as SheetJS reads it: UTF-16 after a byte order mark
 * (`cc2str`), else UTF-8 (`utf8reada`).
 */
export function odsText(bytes: Uint8Array): string {
  if (bytes[0] === 0xff && bytes[1] === 0xfe) {
    return new TextDecoder("utf-16le").decode(bytes.subarray(2));
  }
  if (bytes[0] === 0xfe && bytes[1] === 0xff) {
    return new TextDecoder("utf-16be").decode(bytes.subarray(2));
  }
  return sheetjsUtf8(bytes);
}

/** SheetJS's `str_remove_ng(text, "<!--", "-->")`. */
function withoutComments(text: string): string {
  const out: string[] = [];
  let last = 0;
  let start = text.indexOf("<!--");
  if (start === -1) {
    return text;
  }
  while (start > -1) {
    out.push(text.slice(last, start));
    const end = text.indexOf("-->", start + 4);
    if (end === -1) {
      break;
    }
    last = end + 3;
    start = text.indexOf("<!--", last);
    if (start === -1) {
      out.push(text.slice(last));
    }
  }
  return out.join("");
}

/** SheetJS's `remove_doctype`. */
function withoutDoctype(text: string): string {
  const start = text.slice(0, 1024).indexOf("<!DOCTYPE");
  if (start === -1) {
    return text;
  }
  const next = text.match(/<[\w]/);
  if (!next || next.index === undefined) {
    return text;
  }
  return text.slice(0, start) + text.slice(next.index);
}

/** SheetJS's `xlmlregex`: a tag whose attributes are all `name="value"`. */
const XLML_TAG =
  /<([/]?)([^\s?><!/:"]*:|)([^\s?<>:/"]+)(?:\s+[^<>=?"'\s]+="[^"]*?")*\s*[/]?>/gm;
/** SheetJS's `attregexg`. */
const ATTRIBUTE =
  /\s([^"\s?>/]+)\s*=\s*((?:")([^"]*)(?:")|(?:')([^']*)(?:')|([^'">\s]+))/g;

/** A tag's attributes, keyed and sliced as SheetJS's `parsexmltag` does. */
function attributes(tag: string): Record<string, string> {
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

/** The cell types SheetJS stores; any other value-type fails the read. */
const STRING_TYPES = new Set(["string", "text"]);

/**
 * Cells the repeat attributes in an ods's content.xml add beyond those
 * written out, as SheetJS builds them. Rows past MAX_LOAD_ALL_ROWS, which no
 * read fills, are not counted. Stops once past `limit`.
 */
export function repeatedCells(xml: string, limit: number): number {
  const text = withoutDoctype(withoutComments(xml));
  let extra = 0;
  let row = -1;
  let rowRepeat = 1;
  // The last cell tag's repeat across columns, which every closing tag
  // expands, as SheetJS's `ctag`: a closing tag with no cell open repeats it.
  let columnRepeat: string | undefined;
  // SheetJS's `q.t`: a closing tag skips the cell only when it is a string
  // cell with no text. After a close it is unset, so a stray close fills.
  let stringCell = false;
  // SheetJS's `ctag2`: the last opening cell tag marks an error cell, which
  // is stored whatever its text.
  let errorCell = false;
  // SheetJS's `textpidx`: a paragraph opened since the cell opened.
  let hasText = false;
  for (const match of text.matchAll(XLML_TAG)) {
    const tag = match[0];
    const closing = match[1] === "/";
    const selfClosing = tag.charAt(tag.length - 2) === "/";
    switch (match[3].replace(/_[\s\S]*$/, "")) {
      case "table":
      case "工作表":
        if (!closing && !selfClosing) {
          row = -1;
        }
        break;
      case "table-row":
      case "行": {
        if (closing) {
          row += rowRepeat;
          rowRepeat = 1;
          break;
        }
        const found = attributes(tag);
        if (found.行号) {
          row = Number(found.行号) - 1;
        } else if (row === -1) {
          row = 0;
        }
        rowRepeat = Number(found["number-rows-repeated"]) || 1;
        break;
      }
      case "covered-table-cell":
        if (!closing) {
          columnRepeat = attributes(tag)["number-columns-repeated"];
        }
        break;
      case "table-cell":
      case "数据": {
        if (selfClosing) {
          // Builds at most one cell, but sets what a stray close expands.
          const found = attributes(tag);
          columnRepeat = found["number-columns-repeated"];
          stringCell = (found.数据类型 || found["value-type"]) === "string";
          break;
        }
        if (!closing) {
          const found = attributes(tag);
          columnRepeat = found["number-columns-repeated"];
          const type = found.数据类型 || found["value-type"];
          stringCell = !type || STRING_TYPES.has(type);
          errorCell = /calcext:value-type/i.test(tag);
          hasText = false;
          break;
        }
        const stub = stringCell && !errorCell && !hasText;
        if (!stub && !(MAX_LOAD_ALL_ROWS <= row)) {
          const rows = rowRepeat > 0 ? Math.ceil(rowRepeat) : 0;
          const columns = Number.parseInt(columnRepeat || "1", 10);
          extra += Math.max(rows * (columns > 1 ? columns : 1) - 1, 0);
          if (!(extra <= limit)) {
            return Number.isNaN(extra) ? Number.POSITIVE_INFINITY : extra;
          }
        }
        stringCell = false;
        break;
      }
      case "p":
      case "文本串":
        // SheetJS marks the cell filled on an opening paragraph, and on a
        // closing one when the cell has a string-value; either counts here.
        if (!selfClosing) {
          hasText = true;
        }
        break;
      default:
        break;
    }
  }
  return extra;
}
