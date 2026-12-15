// How a job's `extractor` reads on screen.
//
// A job that ran both extractors is stored as `multi`: one job the caller
// submitted, with one internal run per extractor. Only `kv` and `table` exist
// and a job names each at most once, so `multi` is always both of them.
export function extractorLabel(extractor) {
  if (extractor === "multi") {
    return "kv + table";
  }
  return extractor || "-";
}
