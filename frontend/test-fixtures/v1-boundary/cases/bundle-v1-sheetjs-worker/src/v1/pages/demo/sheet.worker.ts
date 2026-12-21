import { read } from "xlsx";

self.addEventListener("message", (event) => {
  read(event.data, { type: "array" });
});
