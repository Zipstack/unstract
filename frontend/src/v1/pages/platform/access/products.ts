import type { Product } from "@v1/assets/marks";

/*
 * The Products column (G-27, frame A02): the products each member can open,
 * derived from the organisation's products and the member's role, with no
 * per-member grant.
 */

/** What the organisation has, and where API Hub is administered. */
export type ProductAccess = Readonly<{
  /** The organisation's products, in display order. */
  products: readonly Product[];
  /** API Hub's own administration; null leaves the link out. */
  apiHubUrl: string | null;
}>;

/**
 * SEAM: G-27 / P0-T06 entitlements — v1 has no source for the organisation's
 * products yet (no entitlement read on main; cloud keeps them in its
 * subscription plugin). Until one exists this answers null and Access leaves
 * the Products column, its header line and the API Hub line out, as the
 * distribution matrix does for OSS and on-prem.
 */
export function useProductAccess(): ProductAccess | null {
  return null;
}

/**
 * The products a row can open: every product the organisation has for a
 * member who has joined, none for an invitation not yet accepted. Roles do
 * not narrow it today: every role opens every product the organisation has.
 */
export function memberProducts(
  access: ProductAccess,
  joined: boolean,
): readonly Product[] {
  return joined ? access.products : [];
}

export const PRODUCT_NAMES: Readonly<Record<Product, string>> = {
  "document-studio": "Document Studio",
  flow: "Flow",
  llmwhisperer: "LLMWhisperer",
};
