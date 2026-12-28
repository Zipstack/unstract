/*
 * LLMWhisperer's marketplace landing, where a marketplace buyer's purchase is
 * claimed. A host page: the cloud plugin fills the page.lw-marketplace slot
 * with the whole page, so a build without that plugin shows only that the
 * page is not available. Signed-out visitors reach it too (it starts their
 * sign-up), so the filler reads the session with useOptionalSession().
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
    title="Marketplace activation is not available in this build"
    description="Marketplace activation is part of LLMWhisperer on Unstract Cloud."
  />
);

const LOADING = <LoadingDetail label="Loading marketplace activation" />;

const FAILED = (
  <ErrorPanel
    title="Marketplace activation could not be loaded"
    description="Something went wrong while loading this page."
    onRetry={() => window.location.reload()}
    retryLabel="Reload"
  />
);

export function LlmWhispererMarketplacePage(): JSX.Element {
  return (
    <Slot
      id="page.lw-marketplace"
      props={{}}
      fallback={NOT_AVAILABLE}
      loading={LOADING}
      failed={FAILED}
    />
  );
}
