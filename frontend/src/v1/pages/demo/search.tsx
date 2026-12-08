/*
 * Development-only page for the global search panel (P2-T10, UN-4278),
 * before the app shell mounts it: the trigger, the panel and its shortcuts
 * against the real search API. Reachable only with VITE_V1_DEV_ROUTES=true,
 * like the other demo pages; tests/e2e/ui-v1/specs/P2-T10.spec.ts runs on it.
 *
 * No v1 page is declared yet, so the registry's resolveUrl would leave every
 * row unopenable. This page passes a stand-in instead: workflows and Prompt
 * Studio projects "open" back here with `?opened=<page>:<id>`, and every
 * other type stays greyed out ("Can't be opened yet"). The cloud Products
 * source is not wired here.
 */

import { GlobalSearch, type SearchUrlResolver } from "@v1/shell/search";
import type { JSX } from "react";
import { useSearchParams } from "react-router-dom";

/** The pages the stand-in resolver opens; any other page resolves to null. */
export const DEMO_OPENABLE_PAGES: readonly string[] = ["UN03", "UN05"];

export const demoResolveUrl: SearchUrlResolver = (page, _pattern, params) =>
  DEMO_OPENABLE_PAGES.includes(page) && params.orgName && params.id
    ? `/${encodeURIComponent(params.orgName)}/v1-demo-search?${new URLSearchParams(
        { opened: `${page}:${params.id}` },
      )}`
    : null;

export function DemoSearchPage(): JSX.Element {
  const opened = useSearchParams()[0].get("opened");
  return (
    <main
      className="ui:flex ui:flex-col ui:gap-4 ui:p-6"
      data-testid="v1-demo-search"
    >
      <div className="ui:flex ui:items-center ui:gap-2">
        <h1 className="ui:text-page-title">Global search demo</h1>
        <GlobalSearch resolveUrl={demoResolveUrl} />
      </div>
      <p className="ui:text-body-small">
        Open search with the button, ⌘K / Ctrl+K, or /. Workflows and Prompt
        Studio projects open here; every other type shows as “Can't be opened
        yet”.
      </p>
      <p className="ui:text-body-small" data-testid="v1-demo-search-opened">
        {opened ? `Opened ${opened}` : "Nothing opened yet"}
      </p>
    </main>
  );
}
