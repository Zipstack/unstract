/*
 * What the sign-in screens (`/landing`) offer, and the contract of the
 * `landing.*` slots. A build with more products, sign-up or its own sign-in
 * URLs changes the offer through those slots.
 */
import { SIGN_IN_PATH } from "@v1/lib/organizations";
import type { Session } from "@v1/lib/session";
import type { ReactNode } from "react";

/** The query parameter naming the product to land in after login. */
export const SELECTED_PRODUCT = "selectedProduct";

/** What `users/me/product-preference/` stores; any other id gets a 400. */
const STORABLE_PRODUCTS: ReadonlySet<string> = new Set([
  "unstract",
  "llm-whisperer",
  "verticals",
  "flow",
]);

/** The products the sign-in screens can name. */
export type LandingProduct = "flow" | "unstract" | "llm-whisperer";

/** The product a query names, if it is one the backend can store. */
export function selectedProduct(search: string): string | null {
  const product = new URLSearchParams(search).get(SELECTED_PRODUCT);
  return product && STORABLE_PRODUCTS.has(product) ? product : null;
}

/** The sign-in page's own URL naming `product`; a login that returns there stores it. */
export function landingUrl(product: string): string {
  return `${SIGN_IN_PATH}?${new URLSearchParams({ [SELECTED_PRODUCT]: product })}`;
}

/**
 * Document Studio's start page. The onboarding page sends a user whose
 * adapters are set up on to their home, so nobody has to check that first.
 */
export function documentStudioHome(organizationName: string): string {
  return `/${organizationName}/onboard`;
}

/** What this deployment offers on the sign-in screens. */
export type LandingOffer = Readonly<{
  /** The products one account opens here, in display order. */
  products: readonly LandingProduct[];
  loginUrl: string;
  /** Absent where the backend has no sign-up; then only Log in shows. */
  signUpUrl?: string;
  /** Shown above the buttons. */
  notice?: ReactNode;
}>;

/** `landing.offer`: the filler calls `children` with its offer, or shows a loader while it leaves. */
export type LandingOfferProps = Readonly<{
  product: string | null;
  children: (offer: LandingOffer) => ReactNode;
}>;

/** `landing.sign-up`: extra content above the sign-up button. */
export type LandingSignUpProps = Readonly<{ product: string | null }>;

/** `landing.home`: a signed-in visitor; the filler takes them to `product`'s home. */
export type LandingHomeProps = Readonly<{
  session: Session;
  product: string | null;
}>;
