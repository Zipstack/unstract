import { type ProviderCategory, RAIL_ICONS } from "@v1/lib/icons";
import { providerKey } from "@v1/lib/provider";
import type { DefaultCandidate, DefaultSlot } from "@v1/services/defaults";
import type { LucideIcon } from "lucide-react";
import { normaliseProviderName, type Provider } from "./profileFlowSeam";

export type SlotCopy = Readonly<{
  title: string;
  /** "embedding", in "Change the default embedding". */
  noun: string;
  /** Under the card's title: what the default decides. */
  description: string;
  /** The picker's impact line. */
  impact: string;
  icon: LucideIcon;
  category: ProviderCategory;
}>;

/** The four cards, in the order drawn (frame P26). */
export const SLOT_COPY: Readonly<Record<DefaultSlot, SlotCopy>> = {
  llm: {
    title: "Default LLM",
    noun: "LLM",
    description: "The model a new prompt runs against before anyone picks one.",
    impact:
      "New prompts will run against this model until someone picks another. Existing prompts keep the model they use.",
    icon: RAIL_ICONS.llms,
    category: "llm",
  },
  embedding: {
    title: "Default embedding",
    noun: "embedding",
    description:
      "The model, and therefore the vector size, every new index is written with.",
    impact:
      "New indexes will be written with this model, at its vector size. Existing indexes keep the model they were built with.",
    icon: RAIL_ICONS.embedding,
    category: "embedding",
  },
  vector_db: {
    title: "Default vector DB",
    noun: "vector DB",
    description: "Where a new index is stored.",
    impact:
      "New indexes will be stored here. Existing indexes stay where they were written.",
    icon: RAIL_ICONS["vector-dbs"],
    category: "vector-db",
  },
  x2text: {
    title: "Default text extractor",
    noun: "text extractor",
    description: "How a new document is turned into text.",
    impact:
      "New documents will be turned into text with this extractor. Existing documents keep the text already extracted.",
    icon: RAIL_ICONS["text-extractor"],
    category: "text-extractor",
  },
};

/** A provider's display name by adapter id: from the catalogue, else its key. */
export type ProviderNames = (adapterId: string) => string;

export function providerNames(
  providers: readonly Provider[] | undefined,
): ProviderNames {
  const names = new Map((providers ?? []).map((p) => [p.id, p.name]));
  return (adapterId) =>
    names.get(adapterId) ??
    normaliseProviderName(adapterId, providerKey(adapterId));
}

/** "Azure OpenAI · gpt-4o": the provider, and the model when the profile names one. */
export function profileFacts(
  profile: DefaultCandidate,
  providerName: ProviderNames,
): string {
  return [providerName(profile.adapter_id), profile.model]
    .filter(Boolean)
    .join(" · ");
}

/** "used in 3 places", or "not used yet". */
export function usageText(count: number): string {
  if (count <= 0) {
    return "not used yet";
  }
  return `used in ${count} ${count === 1 ? "place" : "places"}`;
}
