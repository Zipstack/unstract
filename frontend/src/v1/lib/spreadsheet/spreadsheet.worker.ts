/*
 * The spreadsheet worker. Parsing runs here so a large or hostile file never
 * blocks the page; the client terminates the worker if it takes too long.
 * Requests are handled one at a time, in order, so a "rows" request sent
 * right after "open" waits for the workbook instead of failing.
 */
import { createSpreadsheetHost } from "./host";
import type { WorkerReply, WorkerRequest } from "./types";

/** The worker global; v1's tsconfig has DOM typings, where `self` is a Window. */
interface WorkerScope {
  postMessage: (message: WorkerReply) => void;
  addEventListener: (
    type: "message",
    listener: (event: MessageEvent<WorkerRequest>) => void,
  ) => void;
}

const scope = self as unknown as WorkerScope;
const host = createSpreadsheetHost();
let queue: Promise<void> = Promise.resolve();

scope.addEventListener("message", (event) => {
  const request = event.data;
  queue = queue.then(async () => {
    scope.postMessage(await host.handle(request));
  });
});
