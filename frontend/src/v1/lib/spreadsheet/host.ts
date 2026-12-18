/*
 * What the spreadsheet worker does with each request, kept apart from the
 * worker's message plumbing so it can be tested without a Worker (happy-dom
 * has none). One host holds one open workbook.
 */
import { MAX_LOAD_ALL_ROWS } from "./limits";
import {
  failureOf,
  type ParsedSheet,
  parseSheet,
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
            sheets[request.sheet] = parseSheet(
              bytes,
              request.sheet,
              MAX_LOAD_ALL_ROWS,
            );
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
