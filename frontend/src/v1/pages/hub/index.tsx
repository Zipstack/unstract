/*
 * API Hub's pages (cloud only). Each is a host page: the cloud plugin fills
 * its `page.hub-*` slot with the whole page, context bar included. Until it
 * does, the host shows the page's title itself, so the bar is never empty.
 */

import {
  EmptyState,
  ErrorState,
  LoadingDetail,
} from "@v1/components/patterns/screen-states";
import { RAIL_ICONS } from "@v1/lib/icons";
import { Slot } from "@v1/lib/plugins";
import { ContextBar } from "@v1/shell";
import type { JSX } from "react";

type HubPageProps = Readonly<{
  slot: "page.hub-home" | "page.hub-subscriptions";
  icon: (typeof RAIL_ICONS)[keyof typeof RAIL_ICONS];
  title: string;
}>;

function HubPage({ slot, icon, title }: HubPageProps): JSX.Element {
  const titled = (state: JSX.Element) => (
    <>
      <ContextBar icon={icon} title={title} />
      {state}
    </>
  );
  return (
    <Slot
      id={slot}
      props={{}}
      fallback={titled(
        <EmptyState
          icon={icon}
          title="This page is not available in this build."
          description="API Hub is not included here."
        />,
      )}
      loading={titled(<LoadingDetail />)}
      failed={titled(
        <ErrorState
          title="This page could not be loaded."
          onRetry={() => window.location.reload()}
          retryLabel="Reload"
        />,
      )}
    />
  );
}

/** Home (AH02). */
export function HubHomePage(): JSX.Element {
  return (
    <HubPage slot="page.hub-home" icon={RAIL_ICONS["hub-home"]} title="Home" />
  );
}

/** My subscriptions (AH07). */
export function HubSubscriptionsPage(): JSX.Element {
  return (
    <HubPage
      slot="page.hub-subscriptions"
      icon={RAIL_ICONS["hub-subscriptions"]}
      title="My Subscriptions"
    />
  );
}
