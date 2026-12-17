/*
 * API Hub's pages (cloud only). Each is a host page: the cloud plugin fills
 * its `page.hub-*` slot with the whole page, context bar included.
 */

import {
  ErrorState,
  LoadingDetail,
} from "@v1/components/patterns/screen-states";
import { Slot } from "@v1/lib/plugins";
import type { JSX } from "react";

type HubSlot = "page.hub-home" | "page.hub-subscriptions";

// No filler (a build without the plugin) or one that failed: the same state.
const UNAVAILABLE = (
  <ErrorState
    title="This page could not be loaded."
    onRetry={() => window.location.reload()}
    retryLabel="Reload"
  />
);

function HubPage({ slot }: Readonly<{ slot: HubSlot }>): JSX.Element {
  return (
    <Slot
      id={slot}
      props={{}}
      fallback={UNAVAILABLE}
      loading={<LoadingDetail />}
      failed={UNAVAILABLE}
    />
  );
}

/** Home (AH02). */
export function HubHomePage(): JSX.Element {
  return <HubPage slot="page.hub-home" />;
}

/** My subscriptions (AH07). */
export function HubSubscriptionsPage(): JSX.Element {
  return <HubPage slot="page.hub-subscriptions" />;
}
