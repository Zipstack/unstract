/*
 * LLMWhisperer's My Account (LW05). A host page: the cloud llm-whisperer
 * plugin fills the page.lw-account slot with the page itself, title included,
 * so a build without that plugin shows only that the page is not available.
 */

import {
  EmptyState,
  ErrorPanel,
  LoadingDetail,
} from "@v1/components/patterns/screen-states";
import { RAIL_ICONS } from "@v1/lib/icons";
import { Slot } from "@v1/lib/plugins";
import type { JSX } from "react";

const NOT_AVAILABLE = (
  <EmptyState
    icon={RAIL_ICONS["lw-account"]}
    title="My Account is not available in this build"
    description="My Account is part of LLMWhisperer on Unstract Cloud."
  />
);

const LOADING = <LoadingDetail label="Loading My Account" />;

const FAILED = (
  <ErrorPanel
    title="My Account could not be loaded"
    description="Something went wrong while loading this page."
    onRetry={() => window.location.reload()}
    retryLabel="Reload"
  />
);

export function LlmWhispererAccountPage(): JSX.Element {
  return (
    <Slot
      id="page.lw-account"
      props={{}}
      fallback={NOT_AVAILABLE}
      loading={LOADING}
      failed={FAILED}
    />
  );
}
