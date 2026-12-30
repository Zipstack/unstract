/*
 * Log in and Sign up, the first screens a user meets. No credentials are
 * entered here: the buttons open the backend's login and sign-up, which hand
 * over to whoever owns them. This build offers Document Studio and no
 * sign-up; a plugin changes the offer through the `landing.*` slots.
 */

import { LoadingDetail } from "@v1/components/patterns/screen-states";
import { ProductMark } from "@v1/components/ui/BrandMark";
import { buttonVariants, Link } from "@v1/components/ui/button";
// biome-ignore lint/style/noRestrictedImports: a login that failed at the provider sits above the button that retries it; the screen itself loaded.
import { InlineAlert } from "@v1/components/ui/feedback";
import { cn } from "@v1/lib/cn";
import {
  type LandingOffer,
  type LandingProduct,
  selectedProduct,
} from "@v1/lib/landing";
import { Slot } from "@v1/lib/plugins";
import { authUrl } from "@v1/services/session";
import type { JSX, ReactNode } from "react";
import { Link as RouterLink, useLocation } from "react-router-dom";
import { LOGIN_ERROR_PARAMS, loginError } from "./loginError";
import { oneAccountLine, PRODUCT_NAMES } from "./products";
import { SidePanel, Wordmark } from "./SidePanel";

const VIEW = "view";
const SIGN_UP = "sign-up";

const LOADING = <LoadingDetail label="Loading sign in" />;

const FOOTER_LINKS = [
  ["Privacy", "https://unstract.com/privacy-policy/"],
  ["Terms", "https://unstract.com/terms-of-service/"],
  ["Docs", "https://docs.unstract.com/"],
] as const;

/** This page's other screen, keeping what the URL says about the visit. */
function screenUrl(search: string, view: "log-in" | "sign-up"): string {
  const params = new URLSearchParams(search);
  for (const key of [VIEW, ...LOGIN_ERROR_PARAMS]) {
    params.delete(key);
  }
  if (view === SIGN_UP) {
    params.set(VIEW, SIGN_UP);
  }
  return `?${params}`;
}

function PrimaryLink({
  href,
  children,
}: Readonly<{ href: string; children: ReactNode }>) {
  return (
    <a href={href} className={cn(buttonVariants({ size: "lg" }), "ui:w-full")}>
      {children}
    </a>
  );
}

function LandsIn({ product }: Readonly<{ product: LandingProduct }>) {
  const { mark, name } = PRODUCT_NAMES[product];
  return (
    <p className="ui:m-0 ui:flex ui:items-center ui:gap-2.5 ui:rounded-md ui:border ui:border-border ui:px-3 ui:py-2.5 ui:text-body-small ui:text-foreground">
      <ProductMark product={mark} />
      <span>
        You'll land in <strong>Unstract {name}</strong> after login
      </span>
    </p>
  );
}

function CrossLink({
  text,
  to,
  children,
}: Readonly<{ text: string; to: string; children: ReactNode }>) {
  return (
    <p className="ui:m-0 ui:text-center ui:text-body-small ui:text-muted-foreground">
      {text}{" "}
      <Link asChild>
        <RouterLink to={to}>{children}</RouterLink>
      </Link>
    </p>
  );
}

function LogIn({
  offer,
  product,
}: Readonly<{ offer: LandingOffer; product: string | null }>) {
  const { search } = useLocation();
  const landing = offer.products.find((p) => p === product);
  return (
    <>
      {landing && <LandsIn product={landing} />}
      <PrimaryLink href={offer.loginUrl}>Log in</PrimaryLink>
      {offer.signUpUrl && (
        <CrossLink text="New here?" to={screenUrl(search, "sign-up")}>
          Sign up
        </CrossLink>
      )}
    </>
  );
}

function SignUp({
  signUpUrl,
  product,
}: Readonly<{ signUpUrl: string; product: string | null }>) {
  const { search } = useLocation();
  return (
    <>
      <Slot id="landing.sign-up" props={{ product }} fallback={null} />
      <PrimaryLink href={signUpUrl}>Create account</PrimaryLink>
      <CrossLink
        text="Already have an account?"
        to={screenUrl(search, "log-in")}
      >
        Log in
      </CrossLink>
    </>
  );
}

function Screen({
  offer,
  product,
}: Readonly<{ offer: LandingOffer; product: string | null }>) {
  const params = new URLSearchParams(useLocation().search);
  // Without a sign-up here, its URL shows Log in rather than a dead end.
  const signUpUrl = params.get(VIEW) === SIGN_UP ? offer.signUpUrl : undefined;
  const error = loginError(params);
  const line = oneAccountLine(offer.products);
  const chooses = signUpUrl && line && product === null;
  return (
    // Its own scroll box, as wide as the window: the app's body neither scrolls nor gets narrower than a desktop.
    <div className="ui:h-dvh ui:w-screen ui:overflow-y-auto ui:bg-card ui:text-card-foreground">
      <div className="ui:flex ui:min-h-full">
        <SidePanel severalProducts={line !== null} />
        <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col ui:px-6 ui:lg:px-9">
          <Wordmark className="ui:mt-6 ui:lg:hidden" />
          <div className="ui:mx-auto ui:flex ui:w-full ui:max-w-93 ui:flex-1 ui:flex-col ui:justify-center ui:gap-5 ui:py-10">
            <div className="ui:flex ui:flex-col ui:gap-2">
              <div className="ui:flex ui:gap-1.5">
                {offer.products.map((id) => (
                  <ProductMark
                    key={id}
                    product={PRODUCT_NAMES[id].mark}
                    className="ui:size-7"
                  />
                ))}
              </div>
              <h1 className="ui:m-0 ui:text-page-title ui:font-semibold ui:text-foreground">
                {signUpUrl ? "Create your account" : "Log in"}
              </h1>
              {line && (
                <p className="ui:m-0 ui:text-body ui:text-muted-foreground">
                  {line}
                  {chooses && " You pick where to start next."}
                </p>
              )}
            </div>
            {error && (
              <InlineAlert
                title={error.title}
                onRetry={() => window.location.assign(offer.loginUrl)}
                retryLabel="Try again"
              >
                {error.detail}
              </InlineAlert>
            )}
            {offer.notice}
            {signUpUrl ? (
              <SignUp signUpUrl={signUpUrl} product={product} />
            ) : (
              <LogIn offer={offer} product={product} />
            )}
          </div>
          <footer className="ui:flex ui:flex-wrap ui:items-center ui:justify-between ui:gap-x-6 ui:gap-y-2 ui:py-6 ui:text-body-small ui:text-muted-foreground">
            <span>© {new Date().getFullYear()} Unstract, Inc.</span>
            <nav aria-label="Legal and help" className="ui:flex ui:gap-5">
              {FOOTER_LINKS.map(([label, href]) => (
                <Link
                  key={label}
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="ui:text-muted-foreground"
                >
                  {label}
                  <span className="ui:sr-only"> (opens in a new tab)</span>
                </Link>
              ))}
            </nav>
          </footer>
        </div>
      </div>
    </div>
  );
}

export function LandingPage(): JSX.Element {
  const product = selectedProduct(useLocation().search);
  const screen = (offer: LandingOffer) => (
    <Screen offer={offer} product={product} />
  );
  return (
    <Slot
      id="landing.offer"
      props={{ product, children: screen }}
      // Also when the plugin fails: logging in must keep working.
      fallback={screen({
        products: ["unstract"],
        loginUrl: authUrl("login", product),
      })}
      loading={LOADING}
    />
  );
}
