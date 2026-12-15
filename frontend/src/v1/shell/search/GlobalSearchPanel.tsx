import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ErrorState } from "@v1/components/patterns/screen-states";
import { IconButton, Kbd } from "@v1/components/ui/button";
// biome-ignore-start lint/style/noRestrictedImports: a dropdown under the search box, too small for the kit's page-sized states; a permanent error has no Retry and a partial result is a warning, which the kit does not draw.
import {
  InlineAlert,
  Skeleton,
  SkeletonText,
} from "@v1/components/ui/feedback";
// biome-ignore-end lint/style/noRestrictedImports: see above
import {
  type CommandGroup,
  type CommandItem,
  CommandPalette,
} from "@v1/components/ui/menu";
import { ACTION_ICONS, RAIL_ICONS, SHELL_ICONS } from "@v1/lib/icons";
import { useSession } from "@v1/lib/session";
import { ApiError, type ApiErrorKind } from "@v1/services/errors";
import {
  globalSearchKeys,
  SEARCH_MAX_LENGTH,
  SEARCH_MIN_LENGTH,
  type SearchGroup,
  type SearchResponse,
  type SearchResult,
} from "@v1/services/globalSearch";
import type { LucideIcon } from "lucide-react";
import { type JSX, type ReactNode, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { addRecent, type RecentItem, readRecent, recentKey } from "./recent";
import { moreUrl, resultUrl, type SearchUrlResolver } from "./routes";
import {
  type ProductSource,
  type SearchSource,
  UNSTRACT_SEARCH_SOURCE,
} from "./sources";

/*
 * The global search panel, on the command palette. It is controlled
 * (`open`, `onOpenChange`); GlobalSearch adds the trigger and the shortcuts.
 *
 * States: before typing (recently opened), loading, results, no results,
 * some types failed, and the whole search failed (retry unless the server
 * says a retry cannot help).
 */

/** The wait after the last keystroke before searching. */
export const SEARCH_DEBOUNCE_MS = 200;

/** One glyph per result type, from the rail it matches. */
const TYPE_ICONS: Readonly<Record<string, LucideIcon>> = {
  prompt_studio_project: RAIL_ICONS["prompt-studio"],
  agentic_project: RAIL_ICONS["agentic-studio"],
  workflow: RAIL_ICONS.workflows,
  api_deployment: RAIL_ICONS["api-deployments"],
  etl_pipeline: RAIL_ICONS["etl-pipelines"],
  task_pipeline: RAIL_ICONS["task-pipelines"],
  review_queue: RAIL_ICONS["human-review"],
  llm: RAIL_ICONS.llms,
  vector_db: RAIL_ICONS["vector-dbs"],
  embedding: RAIL_ICONS.embedding,
  text_extractor: RAIL_ICONS["text-extractor"],
  connector: RAIL_ICONS.connectors,
};

const typeIcon = (type: string): LucideIcon =>
  TYPE_ICONS[type] ?? SHELL_ICONS.search;

/** Shown on a row whose page the registry cannot open yet. */
export const UNAVAILABLE_HINT = "Can't be opened yet";

/** Added to the context line when only the description matched. */
export const DESCRIPTION_MATCH = "Matched in description";

function contextLine(result: SearchResult): string | undefined {
  const viaDescription =
    result.match === "description" || result.match === "description_prefix";
  const parts = [result.context, viaDescription ? DESCRIPTION_MATCH : null];
  const line = parts.filter(Boolean).join(" · ");
  return line === "" ? undefined : line;
}

function useDebounced(value: string, ms: number): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return debounced;
}

export type GlobalSearchPanelProps = Readonly<{
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The route registry's resolver (app/api.ts `resolveUrl`), passed in by the app. */
  resolveUrl: SearchUrlResolver;
  /** Cloud's products source; without one there is no Products group. */
  products?: ProductSource;
  /** Default: Unstract's search API. */
  source?: SearchSource;
  /** Default SEARCH_DEBOUNCE_MS. */
  debounceMs?: number;
}>;

export function GlobalSearchPanel({
  open,
  onOpenChange,
  resolveUrl,
  products,
  source = UNSTRACT_SEARCH_SOURCE,
  debounceMs = SEARCH_DEBOUNCE_MS,
}: GlobalSearchPanelProps): JSX.Element {
  const { user, organization } = useSession();
  const navigate = useNavigate();
  const storageKey = recentKey(user.id, organization.id);
  const [query, setQuery] = useState("");
  const [recent, setRecent] = useState<RecentItem[]>([]);

  // Each opening starts empty, with the recent list as stored now (another
  // tab may have added to it).
  useEffect(() => {
    if (open) {
      setQuery("");
      setRecent(readRecent(storageKey));
    }
  }, [open, storageKey]);

  const trimmed = query.trim();
  const debounced = useDebounced(trimmed, debounceMs);
  const tooLong = trimmed.length > SEARCH_MAX_LENGTH;
  // Searching as soon as the query is long enough; until the debounce
  // settles, the previous results (or the skeleton) stay on screen.
  const searching = trimmed.length >= SEARCH_MIN_LENGTH && !tooLong;

  const search = useQuery({
    queryKey: globalSearchKeys.results(source.id, { q: debounced }),
    queryFn: ({ queryKey: [org], signal }) =>
      source.search({ q: debounced }, { signal, org }),
    // `debounced` lags the box: shortened to fit, it is still too long.
    enabled:
      open &&
      searching &&
      debounced.length >= SEARCH_MIN_LENGTH &&
      debounced.length <= SEARCH_MAX_LENGTH,
    // Keep the last results on screen while the next query loads.
    placeholderData: keepPreviousData,
  });

  const go = (url: string, item?: RecentItem) => {
    if (item) {
      setRecent(addRecent(storageKey, item));
    }
    navigate(url);
  };

  const resultItem = (
    result: SearchResult,
    label: string,
    idPrefix = "",
  ): CommandItem => {
    const url = resultUrl(
      result.route,
      organization.name,
      source.routes,
      resolveUrl,
    );
    const recentItem: RecentItem = {
      type: result.type,
      id: result.id,
      name: result.name,
      label,
      route: result.route,
    };
    return {
      id: `${idPrefix}${result.type}:${result.id}`,
      label: result.name,
      icon: typeIcon(result.type),
      description: contextLine(result),
      disabled: url === null,
      shortcut: url === null ? UNAVAILABLE_HINT : undefined,
      onSelect: url === null ? undefined : () => go(url, recentItem),
    };
  };

  const productItems: CommandItem[] =
    products && trimmed.length >= SEARCH_MIN_LENGTH
      ? products(trimmed).map((product) => ({
          id: `product:${product.id}`,
          label: product.name,
          icon: product.icon ?? SHELL_ICONS.productSwitcher,
          description: product.description,
          // Opening the product you are in does nothing.
          disabled: product.current,
          shortcut: product.current ? "Current" : undefined,
          onSelect: product.open,
        }))
      : [];

  // `query` is the one the response answered, which lags the input while
  // the next search loads.
  const resultGroup = (group: SearchGroup, query: string): CommandGroup => {
    const items = group.results.map((result) =>
      resultItem(result, group.label),
    );
    const more = group.has_more
      ? moreUrl(
          group.type,
          query,
          organization.name,
          source.lists,
          resolveUrl,
          source.listSearchParam,
        )
      : null;
    if (more !== null) {
      items.push({
        id: `more:${group.type}`,
        label: `More ${group.label}`,
        icon: ACTION_ICONS.next,
        onSelect: () => go(more),
      });
    }
    return { id: `type:${group.type}`, heading: group.label, items };
  };

  const data = searching ? search.data : undefined;
  const groups: CommandGroup[] = [];
  if (productItems.length > 0) {
    groups.push({ id: "products", heading: "Products", items: productItems });
  }
  if (!searching && trimmed.length < SEARCH_MIN_LENGTH && recent.length > 0) {
    groups.push({
      id: "recent",
      heading: "Recently opened",
      items: recent.map((item) =>
        resultItem(
          {
            type: item.type,
            id: item.id,
            name: item.name,
            context: item.label,
            match: "name",
            route: item.route,
          },
          item.label,
          "recent:",
        ),
      ),
    });
  }
  for (const group of data?.groups ?? []) {
    groups.push(resultGroup(group, data?.query ?? ""));
  }
  const hasRows = groups.some((group) => group.items.length > 0);
  // The results on screen answer an earlier query until this one's arrive;
  // Enter waits for them rather than opening an old row.
  const pending =
    data !== undefined && (trimmed !== debounced || search.isPlaceholderData);

  const notice = noticeFor({
    trimmed,
    settled: trimmed === debounced,
    tooLong,
    searching,
    search,
    labels: source.labels,
  });

  return (
    <CommandPalette
      open={open}
      onOpenChange={onOpenChange}
      title="Search"
      label="Search"
      placeholder="Search projects, workflows, deployments, adapters…"
      filter={false}
      query={query}
      onQueryChange={setQuery}
      groups={groups}
      homeEndKeys
      pending={pending}
      emptyText={notice.text}
      emptyContent={notice.content}
      banner={
        hasRows && notice.content && notice.banner ? (
          <div className="ui:border-b ui:border-border ui:p-2">
            {notice.content}
          </div>
        ) : undefined
      }
      inputEnd={
        <IconButton
          aria-label="Close search"
          icon={ACTION_ICONS.close}
          size="sm"
          onClick={() => onOpenChange(false)}
        />
      }
      footer={<SearchHints />}
    />
  );
}

type Notice = Readonly<{
  /** Announced, and shown as text when there is no `content`. */
  text: string;
  /** Shown in place of the rows when there are none. */
  content?: ReactNode;
  /** Also shown above the rows when there are some. */
  banner?: boolean;
}>;

type NoticeInput = Readonly<{
  trimmed: string;
  /** The debounce has caught up: the input is the query last requested. */
  settled: boolean;
  tooLong: boolean;
  searching: boolean;
  search: Readonly<{
    data: SearchResponse | undefined;
    error: Error | null;
    isPending: boolean;
    /** The data is the previous query's, kept while this one loads. */
    isPlaceholderData: boolean;
    refetch: () => unknown;
  }>;
  labels: Readonly<Record<string, string>>;
}>;

function Hint({ children }: Readonly<{ children: ReactNode }>): JSX.Element {
  return (
    <p className="ui:m-0 ui:px-3 ui:py-6 ui:text-center ui:font-sans ui:text-body-small ui:text-muted-foreground">
      {children}
    </p>
  );
}

/** What to show besides the rows, for each state of the panel. */
function noticeFor({
  trimmed,
  settled,
  tooLong,
  searching,
  search,
  labels,
}: NoticeInput): Notice {
  const { data, error, isPending, isPlaceholderData, refetch } = search;
  const retry = () => {
    refetch();
  };
  if (tooLong) {
    return tooLongNotice();
  }
  if (!searching) {
    return hintNotice(trimmed);
  }
  if (error && !data) {
    return errorNotice(error, retry);
  }
  if (isPending || !data || isStaleEmpty(data, isPlaceholderData, settled)) {
    return loadingNotice();
  }
  if (data.failed_types.length > 0) {
    return failedTypesNotice(data, labels, retry);
  }
  return noMatchNotice(data.query);
}

/**
 * An empty answer to an earlier query (still debouncing, or loading the
 * next one) says nothing about the query in the box.
 */
function isStaleEmpty(
  data: SearchResponse,
  isPlaceholderData: boolean,
  settled: boolean,
): boolean {
  return (isPlaceholderData || !settled) && data.groups.length === 0;
}

function tooLongNotice(): Notice {
  const text = `Search terms can be at most ${SEARCH_MAX_LENGTH} characters.`;
  return { text, content: <Hint>{text}</Hint>, banner: true };
}

function hintNotice(trimmed: string): Notice {
  const text =
    trimmed.length === 0
      ? "Search projects, workflows, deployments, adapters and connectors you can open."
      : `Type at least ${SEARCH_MIN_LENGTH} characters to search.`;
  return { text, content: <Hint>{text}</Hint> };
}

// Errors a retry would repeat, by kind; a 500 (`search_failed`: every type
// failed with a bug) is one too. Anything else (503 `search_unavailable`,
// network) may clear on a retry.
const PERMANENT_ERRORS: Readonly<Partial<Record<ApiErrorKind, string>>> = {
  validation: "Search couldn't use these search terms. Try different ones.",
  client: "Search couldn't handle this request.",
  forbidden: "You don't have permission to search here.",
};
const SERVER_BUG =
  "Something went wrong on our side, and trying again won't help.";

function errorNotice(error: Error, retry: () => void): Notice {
  const api = error instanceof ApiError ? error : undefined;
  const permanentDetail =
    api?.status === 500 ? SERVER_BUG : api && PERMANENT_ERRORS[api.kind];
  const permanent = permanentDetail !== undefined;
  const requestId = api?.requestId;
  const title = permanent
    ? "Search failed"
    : "Search isn't available right now";
  const detail =
    permanentDetail ??
    "Your projects and workflows are fine; only search didn't answer. Try again in a moment.";
  return {
    text: `${title}. ${detail}`,
    banner: true,
    content: (
      <div className="ui:p-2">
        {permanent ? (
          // ErrorState always offers Retry, and a retry here would fail again.
          <InlineAlert kind="error" title={title}>
            {detail}
            {requestId ? ` Request ID: ${requestId}` : null}
          </InlineAlert>
        ) : (
          <ErrorState
            title={title}
            requestId={requestId}
            onRetry={retry}
            retryLabel="Try again"
          >
            {detail}
          </ErrorState>
        )}
      </div>
    ),
  };
}

function loadingNotice(): Notice {
  return {
    text: "Searching…",
    content: (
      <div className="ui:p-3">
        <Skeleton label="Searching">
          <SkeletonText lines={3} />
          <SkeletonText lines={3} />
        </Skeleton>
      </div>
    ),
  };
}

function failedTypesNotice(
  data: SearchResponse,
  labels: Readonly<Record<string, string>>,
  retry: () => void,
): Notice {
  const names = data.failed_types.map((type) => labels[type] ?? type);
  const title =
    data.groups.length === 0
      ? `No results for “${data.query}”, but some types couldn't be searched`
      : "Some results may be missing";
  const detail = `${names.join(", ")} couldn't be searched.`;
  return {
    text: `${title}. ${detail}`,
    banner: true,
    content: (
      <div className="ui:p-2">
        <InlineAlert
          kind="warning"
          title={title}
          onRetry={retry}
          retryLabel="Try again"
        >
          {detail}
        </InlineAlert>
      </div>
    ),
  };
}

function noMatchNotice(query: string): Notice {
  const text = `Nothing matches “${query}”`;
  return {
    text,
    content: (
      <div className="ui:flex ui:flex-col ui:items-center ui:gap-1 ui:px-6 ui:py-8 ui:text-center ui:font-sans">
        <p className="ui:m-0 ui:text-body-small ui:font-semibold ui:text-foreground">
          {text}
        </p>
        <p className="ui:m-0 ui:text-caption ui:text-muted-foreground">
          Search covers the names and descriptions of everything you can open in
          this organisation. Check the spelling, or try a shorter word.
        </p>
      </div>
    ),
  };
}

function SearchHints(): JSX.Element {
  const hint = (keys: readonly string[], text: string) => (
    <div className="ui:flex ui:items-center ui:gap-1">
      {keys.map((key) => (
        <Kbd key={key}>{key}</Kbd>
      ))}
      <div>{text}</div>
    </div>
  );
  return (
    <>
      {hint(["↑", "↓"], "to move")}
      {hint(["↵"], "to open")}
      {hint(["esc"], "to close")}
    </>
  );
}
