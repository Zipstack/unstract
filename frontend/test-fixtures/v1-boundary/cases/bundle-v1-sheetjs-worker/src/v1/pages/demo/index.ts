export const render = () =>
  new Worker(new URL("./sheet.worker.ts", import.meta.url), { type: "module" });
