import { sampleWorkbook, workbookBytes } from "@v1/test/fixtures/spreadsheets";
import { expect, it, vi } from "vitest";
import type { WorkerReply, WorkerRequest } from "./types";

it("answers requests in the order they arrive", async () => {
  let listener: ((event: MessageEvent<WorkerRequest>) => void) | undefined;
  const replies: WorkerReply[] = [];
  vi.stubGlobal("self", {
    addEventListener: (
      _type: string,
      handler: (event: MessageEvent<WorkerRequest>) => void,
    ) => {
      listener = handler;
    },
    postMessage: (reply: WorkerReply) => replies.push(reply),
  });
  await import("./spreadsheet.worker");
  const send = (data: WorkerRequest) =>
    listener?.({ data } as MessageEvent<WorkerRequest>);

  // Rows asked for before the open has finished still find the workbook.
  send({
    id: 1,
    type: "open",
    bytes: workbookBytes(sampleWorkbook(), "xlsx").slice().buffer,
    format: "xlsx",
  });
  send({
    id: 2,
    type: "rows",
    sheet: 0,
    rowStart: 0,
    rowEnd: 1,
    columnStart: 0,
    columnEnd: 1,
  });
  await vi.waitFor(() => expect(replies).toHaveLength(2));
  expect(replies.map((reply) => reply.id)).toEqual([1, 2]);
  expect(replies[1]).toMatchObject({ ok: true, rows: [["Name"]] });
});
