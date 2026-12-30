import type { Product } from "@v1/assets/marks";
import type { LandingProduct } from "@v1/lib/landing";

export const PRODUCT_NAMES: Readonly<
  Record<LandingProduct, Readonly<{ mark: Product; name: string }>>
> = {
  flow: { mark: "flow", name: "Flow" },
  unstract: { mark: "document-studio", name: "Document Studio" },
  "llm-whisperer": { mark: "llmwhisperer", name: "LLMWhisperer" },
};

const LIST = new Intl.ListFormat("en-GB", { type: "conjunction" });

/** "One account for Unstract Flow, Document Studio and LLMWhisperer."; null for a single product. */
export function oneAccountLine(
  products: readonly LandingProduct[],
): string | null {
  return products.length < 2
    ? null
    : `One account for Unstract ${LIST.format(products.map((p) => PRODUCT_NAMES[p].name))}.`;
}
