import { StatusChip, type StatusTone } from "@v1/components/ui/display";
import type { JSX } from "react";
import type { DocumentState } from "./documentFacts";

const LABEL: Record<DocumentState, string> = {
  parsed: "Parsed",
  pending: "Pending",
  processing: "Processing",
  failed: "Failed",
};

// Pending has not been indexed yet; Processing is indexing now.
const TONE: Record<DocumentState, StatusTone> = {
  parsed: "done",
  pending: "not-started",
  processing: "waiting",
  failed: "failed",
};

/** A document's state as a status chip: Parsed, Pending, Processing or Failed. */
export function StatusBadge({
  state,
}: Readonly<{ state: DocumentState }>): JSX.Element {
  return <StatusChip tone={TONE[state]}>{LABEL[state]}</StatusChip>;
}
