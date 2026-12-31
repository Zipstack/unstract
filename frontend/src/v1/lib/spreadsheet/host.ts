/*
 * What the spreadsheet worker does with each request, kept apart from the
 * worker's message plumbing so it can be tested without a Worker (happy-dom
 * has none). One host holds one open workbook.
 */
import { MAX_LOAD_ALL_ROWS } from "./limits";
import {
  failureOf,
  loadCodePages,
  type ParsedSheet,
  parseSheets,
  parseWorkbook,
  readBlock,
  summarise,
} from "./parseWorkbook";
import { preflight } from "./preflight";
import type { WorkerReply, WorkerRequest } from "./types";

export interface SpreadsheetHost {
  handle: (request: WorkerRequest) => Promise<WorkerReply>;
}

export function createSpreadsheetHost(): SpreadsheetHost {
  let bytes: Uint8Array | null = null;
  let sheets: ParsedSheet[] = [];

  const sheetAt = (index: number): ParsedSheet | undefined => sheets[index];

  async function handle(request: WorkerRequest): Promise<WorkerReply> {
    const { id } = request;
    try {
      switch (request.type) {
        case "open": {
          const opened = new Uint8Array(request.bytes);
          const refusal = await preflight(opened, request.format);
          if (refusal) {
            return { id, ok: false, failure: refusal };
          }
          if (request.format === "xls") {
            // The tables come in a chunk of their own; one that fails to
            // download says nothing about the file.
            try {
              await loadCodePages();
            } catch {
              return { id, ok: false, failure: { kind: "stopped" } };
            }
          }
          const workbook = parseWorkbook(opened);
          bytes = opened;
          sheets = [...workbook.sheets];
          return { id, ok: true, type: "open", info: summarise(workbook) };
        }
        case "rows": {
          const sheet = sheetAt(request.sheet);
          if (!sheet) {
            return {
              id,
              ok: false,
              failure: { kind: "failed", message: "No such sheet." },
            };
          }
          return {
            id,
            ok: true,
            type: "rows",
            rows: readBlock(sheet, request),
          };
        }
        case "loadAll": {
          const sheet = sheetAt(request.sheet);
          if (!bytes || !sheet) {
            return {
              id,
              ok: false,
              failure: { kind: "failed", message: "No such sheet." },
            };
          }
          if (sheet.meta.kind === "grid" && sheet.meta.truncated) {
            const read = parseSheets(bytes, request.sheet, MAX_LOAD_ALL_ROWS);
            const loaded = read.get(request.sheet);
            // A fault past the first rows shows only now; the rows already
            // read stay, and the failure is this request's alone.
            if (loaded?.meta.kind !== "grid") {
              return {
                id,
                ok: false,
                failure: {
                  kind: "failed",
                  message: "The rest of this sheet could not be read.",
                },
              };
            }
            // Sheets an xls or ods read parsed too are kept, since they are
            // paid for; each is kept only where it read more than before.
            for (const [index, other] of read) {
              const before = sheets[index];
              if (
                other.meta.kind === "grid" &&
                before?.meta.kind === "grid" &&
                other.meta.rowCount >= before.meta.rowCount
              ) {
                sheets[index] = other;
              }
            }
          }
          const loaded = sheetAt(request.sheet) ?? sheet;
          return { id, ok: true, type: "loadAll", sheet: loaded.meta };
        }
      }
    } catch (error) {
      return { id, ok: false, failure: failureOf(error) };
    }
  }

  return { handle };
}
