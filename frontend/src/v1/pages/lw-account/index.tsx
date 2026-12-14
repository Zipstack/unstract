/*
 * LLMWhisperer's My Account (LW05). A host page: the cloud llm-whisperer
 * plugin fills the page.lw-account slot with the page itself, title included,
 * so a build without that plugin shows only that the page is not available.
 */

import {
  InlineAlert,
  Skeleton,
  SkeletonBlock,
} from "@v1/components/ui/feedback";
import { Slot } from "@v1/lib/plugins";
import type { JSX } from "react";

const NOT_AVAILABLE = (
  <InlineAlert kind="info" title="My Account is not available in this build." />
);

const LOADING = (
  <Skeleton label="Loading My Account">
    <SkeletonBlock />
  </Skeleton>
);

const FAILED = (
  <InlineAlert
    title="My Account could not be loaded."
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
