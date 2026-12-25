export const render = () =>
  import("xlsx").then(({ read }) => read(new Uint8Array(), { type: "array" }));
