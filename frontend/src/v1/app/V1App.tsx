/*
 * The v1 tree: its own providers and routes, never inside a v0 layout or
 * guard. Loaded lazily by the version switch, so v1's code reaches the
 * browser only when a v1 page renders; its styles are in the global
 * stylesheet (vite.config.js sets cssCodeSplit: false). The Toaster mounts
 * here, once, so `notify()` reaches the user on every v1 page, and so do the
 * one QueryClient and the plugin slots. The ConfirmHost mounts beside each
 * page, inside its gate, so confirm content can use the page's session and
 * route. Each page renders behind its session guard (`app/session/`), and a
 * signed-in page inside the shell (`shell/`) of the product its routes belong
 * to, which RouteGate mounts inside the gates.
 */

import { QueryClientProvider } from "@tanstack/react-query";
import { createQueryClient } from "@v1/app/query";
import type { RegistryEntry } from "@v1/app/registry/types";
import { RouteGate } from "@v1/app/session/RouteGate";
import { ThemeProvider } from "@v1/app/theme/ThemeProvider";
import { type ConfirmError, ConfirmHost } from "@v1/components/ui/dialog";
import { Toaster } from "@v1/components/ui/feedback";
import { API_HUB_PREFIX, LLM_WHISPERER_PREFIX } from "@v1/lib/organizations";
import { PluginProvider } from "@v1/lib/plugins";
import { PluginSlot } from "@v1/plugins";
import { onSessionExpired } from "@v1/services/context";
import { isCancelled, toApiError } from "@v1/services/errors";
import { signOutAndLeave } from "@v1/services/session";
import {
  API_HUB,
  DOCUMENT_STUDIO,
  LLM_WHISPERER,
  type ShellProduct,
} from "@v1/shell";
import { type JSX, Suspense, useEffect } from "react";
import { Route, Routes, useLocation } from "react-router-dom";
import { PAGE_COMPONENTS } from "./pages";

export type V1AppProps = Readonly<{ entry: RegistryEntry }>;

/** One cache for the v1 tree, kept across v1 pages; exported so tests can clear it. */
export const v1QueryClient = createQueryClient();

const PRODUCT_PREFIXES = [
  [LLM_WHISPERER, `/${LLM_WHISPERER_PREFIX}/:orgName/`],
  [API_HUB, `/${API_HUB_PREFIX}/`],
  [DOCUMENT_STUDIO, "/:orgName/"],
] as const;

/** The pattern is the prefix itself (without its final `/`) or lies below it. */
const within = (path: string, prefix: string): boolean =>
  path.startsWith(prefix) || `${path}/` === prefix;

/**
 * The product whose shell frames this page, or null for a page outside any
 * shell. A page is framed when it is signed in and every route sits under one
 * product's prefix. The prefixes of Document Studio and LLMWhisperer hold the
 * organisation; API Hub's URLs have none, and its shell takes the
 * organisation from the session.
 */
export function shellProduct(entry: RegistryEntry): ShellProduct | null {
  const routes = entry.v1Routes;
  // A public page keeps one frame whether or not the visitor is signed in.
  if (
    entry.access === "guest" ||
    entry.access === "public" ||
    routes.length === 0
  ) {
    return null;
  }
  const found = PRODUCT_PREFIXES.find(([, prefix]) =>
    routes.every((path) => within(path, prefix)),
  );
  return found ? found[0] : null;
}

// A failed confirm action shows what reportApiError would toast: nothing for a cancel or an expired session.
const describeError = (error: unknown): ConfirmError | null => {
  if (isCancelled(error)) {
    return null;
  }
  const { kind, message, requestId } = toApiError(error);
  const persistent = kind === "subscription";
  return kind === "unauthenticated"
    ? null
    : { title: message, requestId, persistent };
};

// One per page: a move to another of its paths closes the confirms of the last.
function PageConfirmHost(): JSX.Element {
  const { pathname } = useLocation();
  return <ConfirmHost describeError={describeError} scope={pathname} />;
}

export function V1App({ entry }: V1AppProps): JSX.Element {
  // An expired session signs out as v0 does, and lands where v0's logout does.
  useEffect(() => onSessionExpired(signOutAndLeave), []);
  const Page = PAGE_COMPONENTS[entry.page];
  if (!Page) {
    throw new Error(`v1 page ${entry.page} is registered but has no component`);
  }
  const page = (
    <RouteGate access={entry.access} shell={shellProduct(entry)}>
      <Page />
      <PageConfirmHost />
    </RouteGate>
  );
  return (
    <QueryClientProvider client={v1QueryClient}>
      <ThemeProvider>
        <PluginProvider slot={PluginSlot}>
          <Suspense fallback={null}>
            <Routes>
              {entry.v1Routes.map((path) => (
                <Route key={path} path={path} element={page} />
              ))}
            </Routes>
          </Suspense>
        </PluginProvider>
        <Toaster />
      </ThemeProvider>
    </QueryClientProvider>
  );
}
