import { read } from "xlsx";

export const render = () => read(new Uint8Array(), { type: "array" });
