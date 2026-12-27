/*
 * LLMWhisperer's custom plan checkout, which hands a signed-in user to Stripe
 * for a plan sales prepared. A host page: the cloud plugin fills the
 * page.lw-checkout slot with the whole page, so a build without that plugin
 * shows only that the page is not available.
 */

import {
  EmptyState,
  ErrorPanel,
  LoadingDetail,
} from "@v1/components/patterns/screen-states";
import { STATUS_ICONS } from "@v1/lib/icons";
import { Slot } from "@v1/lib/plugins";
import type { JSX } from "react";

const NOT_AVAILABLE = (
  <EmptyState
    icon={STATUS_ICONS.info}
    title="Custom plan checkout is not available in this build"
    description="Custom plan checkout is part of LLMWhisperer on Unstract Cloud."
  />
);

const LOADING = <LoadingDetail label="Loading custom plan checkout" />;

const FAILED = (
  <ErrorPanel
    title="Custom plan checkout could not be loaded"
    description="Something went wrong while loading this page."
    onRetry={() => window.location.reload()}
    retryLabel="Reload"
  />
);

export function LlmWhispererCheckoutPage(): JSX.Element {
  return (
    <Slot
      id="page.lw-checkout"
      props={{}}
      fallback={NOT_AVAILABLE}
      loading={LOADING}
      failed={FAILED}
    />
  );
}
