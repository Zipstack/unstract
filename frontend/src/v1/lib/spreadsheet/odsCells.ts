/*
 * Counts what an ods's markup makes SheetJS build beyond its own bytes,
 * before SheetJS reads it. SheetJS expands `number-rows-repeated` x
 * `number-columns-repeated` for each filled cell, copying its text into
 * every one, before its row limit applies; it turns `text:s text:c="N"`
 * into N spaces; and each closing paragraph reads the text again from where
 * the last paragraph, or the cell, began. A few bytes can ask for billions
 * of cells or gigabytes of text.
 *
 * The count reads content.xml the way SheetJS 0.20.3's ods reader
 * (`parse_content_xml`, `parse_text_p`) does, or the two would see
 * different files: the same byte decoding (`cc2str`, `utf8reada`), comment
 * and doctype stripping (`str_remove_ng`, `remove_doctype`), tag pattern
 * (`xlmlregex`), attribute rules (`parsexmltag`) and cell state. It assumes
 * the ods is read without stub cells, as parseWorkbook reads it: SheetJS
 * then builds no empty or covered cell. Where SheetJS would skip a cell or
 * a paragraph for a reason the count does not follow (a state error, a
 * paragraph in master styles), the count keeps it: it may count more than
 * SheetJS builds, never less. Update this file with SheetJS.
 */
import {
  MAX_LOAD_ALL_ROWS,
  MAX_ODS_SPACES,
  MAX_ODS_TEXT,
  MAX_REPEATED_CELLS,
} from "./limits";
import { attributes } from "./xmlTags";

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
/** The cell types SheetJS stores; any other value-type fails the read. */
const STRING_TYPES = new Set(["string", "text"]);

/** What SheetJS builds beyond the file's own bytes. */
export interface OdsExpansion {
  /** Cells repeats add beyond those written out. */
  readonly cells: number;
  /** Characters of text read again, or copied into repeated cells. */
  readonly text: number;
  /** Spaces `text:s` elements ask for, each time their paragraph is read. */
  readonly spaces: number;
}

export interface OdsLimits {
  readonly cells: number;
  readonly text: number;
  readonly spaces: number;
}

const ODS_LIMITS: OdsLimits = {
  cells: MAX_REPEATED_CELLS,
  text: MAX_ODS_TEXT,
  spaces: MAX_ODS_SPACES,
};

/** `parse_text_p`'s spaces, looser than its pattern so none is missed. */
const SPACES = /<text:s[\t\n\r ]+text:c="(\d+)"[\t\n\r ]*\/>/g;

function spacesIn(text: string): number {
  let spaces = 0;
  for (const [, count] of text.matchAll(SPACES)) {
    spaces += Number(count);
  }
  return spaces;
}

/**
 * Cells the repeat attributes in an ods's content.xml add beyond those
 * written out, as SheetJS builds them. Rows past MAX_LOAD_ALL_ROWS, which no
 * read fills, are not counted. Stops once past `limit`.
 */
export function repeatedCells(xml: string, limit: number): number {
  return odsExpansion(xml, {
    cells: limit,
    text: Number.POSITIVE_INFINITY,
    spaces: Number.POSITIVE_INFINITY,
  }).cells;
}

/** Whether `expansion` is past any of `limits`. */
export function exceeds(
  expansion: OdsExpansion,
  limits: OdsLimits = ODS_LIMITS,
): boolean {
  return !(
    expansion.cells <= limits.cells &&
    expansion.text <= limits.text &&
    expansion.spaces <= limits.spaces
  );
}

/**
 * What an ods's content.xml makes SheetJS build beyond its bytes. Stops
 * once past any of `limits`.
 */
export function odsExpansion(
  xml: string,
  limits: OdsLimits = ODS_LIMITS,
): OdsExpansion {
  const text = withoutDoctype(withoutComments(xml));
  let extra = 0;
  let reread = 0;
  let spaces = 0;
  const result = (): OdsExpansion => ({
    cells: Number.isNaN(extra) ? Number.POSITIVE_INFINITY : extra,
    text: reread,
    spaces,
  });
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
  // Where SheetJS's next paragraph read starts (`textpidx`); never past it.
  let readFrom = 0;
  // Whether a paragraph opened since the last read, so the next one is new.
  let fresh = false;
  // The length of SheetJS's `textp`, and of the cell's annotations.
  let cellText = 0;
  let noteText = 0;
  // An annotation's saved state, as SheetJS's `oldtextp`.
  let saved = { readFrom: 0, fresh: false, cellText: 0 };
  let masterStyles = 0;
  for (const match of text.matchAll(XLML_TAG)) {
    const tag = match[0];
    const closing = match[1] === "/";
    const selfClosing = tag.charAt(tag.length - 2) === "/";
    switch (match[3].replace(/_[\s\S]*$/, "")) {
      case "master-styles":
        if (closing) {
          masterStyles -= 1;
        } else if (!selfClosing) {
          masterStyles += 1;
        }
        break;
      case "annotation":
        if (closing) {
          noteText += cellText;
          ({ readFrom, fresh, cellText } = saved);
        } else if (!selfClosing) {
          saved = { readFrom, fresh, cellText };
          readFrom = 0;
          fresh = false;
          cellText = 0;
        }
        break;
      // SheetJS's "ignore state" tags, opening, closing or self-closing,
      // empty `textp` and send the next paragraph read back to the start.
      case "meta":
      case "元数据":
      case "settings":
      case "config-item-set":
      case "config-item-map-indexed":
      case "config-item-map-entry":
      case "config-item-map-named":
      case "shapes":
      case "frame":
      case "text-box":
      case "image":
      case "data-pilot-tables":
      case "list-style":
      case "form":
      case "dde-links":
      case "event-listeners":
      case "chart":
        readFrom = 0;
        fresh = false;
        cellText = 0;
        break;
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
        cellText = 0;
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
          readFrom = 0;
          fresh = false;
          cellText = found["string-value"]?.length ?? 0;
          noteText = 0;
          break;
        }
        const stub = stringCell && !errorCell && !hasText;
        if (!stub && !(MAX_LOAD_ALL_ROWS <= row)) {
          const rows = rowRepeat > 0 ? Math.ceil(rowRepeat) : 0;
          const columns = Number.parseInt(columnRepeat || "1", 10);
          const copies = Math.max(rows * (columns > 1 ? columns : 1) - 1, 0);
          extra += copies;
          // Each copy holds the text as its value, its display text and its
          // rich-text runs, and its annotations.
          reread += copies * (3 * cellText + noteText);
        }
        stringCell = false;
        cellText = 0;
        noteText = 0;
        break;
      }
      case "p":
      case "文本串":
        if (selfClosing) {
          cellText += 1;
          break;
        }
        // SheetJS marks the cell filled on an opening paragraph, and on a
        // closing one when the cell has a string-value; either counts here.
        hasText = true;
        if (!closing) {
          // A paragraph in master styles may not move SheetJS's start, so
          // the count keeps the earlier one.
          if (masterStyles === 0) {
            readFrom = match.index + tag.length;
            fresh = true;
          }
          break;
        }
        {
          const read = text.slice(readFrom, match.index);
          const readSpaces = spacesIn(read);
          spaces += readSpaces;
          if (!fresh) {
            reread += read.length;
          }
          fresh = false;
          cellText += (cellText > 0 ? 1 : 0) + read.length + readSpaces;
        }
        break;
      default:
        break;
    }
    if (
      !(
        extra <= limits.cells &&
        reread <= limits.text &&
        spaces <= limits.spaces
      )
    ) {
      return result();
    }
  }
  return result();
}
