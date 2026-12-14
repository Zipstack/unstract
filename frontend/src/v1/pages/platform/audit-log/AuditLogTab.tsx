/*
 * Platform → Audit log (P3-T09, frame P31) on the PB-T01 endpoints
 * (`services/audit.ts`). Admins only: a member sees the no-permission state
 * inside the tab, and so does anyone the API answers with a 403.
 *
 * SEAM: P3-T06 UN-4351 — the Platform page (pages/platform/index.tsx) renders
 * <AuditLogTab /> for its "audit-log" tab in place of its PendingTab, and
 * hides the tab from members (D-13). Until the frame is on main nothing
 * mounts this tab; the registry entry and page-17 go-live come with it.
 */

import { useMutation, useQuery } from "@tanstack/react-query";
import { NoPermission } from "@v1/components/patterns/NoPermission";
import { Button } from "@v1/components/ui/button";
import { DataTable, type DataTableColumn } from "@v1/components/ui/data-table";
import { Badge } from "@v1/components/ui/display";
import {
  defineListState,
  ListToolbar,
  useListState,
} from "@v1/components/ui/list-toolbar";
import { toast } from "@v1/lib/notify";
import { isAdmin } from "@v1/lib/permissions";
import { useSession } from "@v1/lib/session";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import {
  type AuditEvent,
  type AuditExport,
  type AuditFilters,
  auditQueries,
  exportAuditEvents,
} from "@v1/services/audit";
import { ApiError, toApiError } from "@v1/services/errors";
import { Download } from "lucide-react";
import { type JSX, useEffect, useMemo, useState } from "react";
import { EventDetail } from "./EventDetail";
import {
  actorText,
  changeLine,
  countLine,
  DEFAULT_RANGE,
  formatWhen,
  RANGE_OPTIONS,
  rangeStart,
  retentionNote,
} from "./model";

const AUDIT_LIST = defineListState({
  filters: {
    action: { label: "Action", multiple: true, allLabel: "Any action" },
    actor: { label: "Who", allLabel: "Anyone" },
    // P1-T19's date-range control is not on main; the toolbar's `dateRange`
    // slot takes it once it is. Until then the range is a facet, so it lives
    // in the URL with the rest.
    range: {
      label: "When",
      allLabel: "Whole retention period",
      options: RANGE_OPTIONS,
      defaultValue: [DEFAULT_RANGE],
    },
  },
});

const LABEL = "audit events";

/** The export's 413: more than 10,000 matching events. */
const TOO_LARGE = 413;

const COLUMNS: readonly DataTableColumn<AuditEvent>[] = [
  {
    id: "when",
    header: "When",
    width: "md",
    cell: (e) => (
      <time dateTime={e.occurred_at} className="ui:text-muted-foreground">
        {formatWhen(e.occurred_at)}
      </time>
    ),
  },
  {
    id: "who",
    header: "Who",
    width: "xl",
    cell: (e) => (
      <span className="ui:flex ui:min-w-0 ui:items-center ui:gap-2">
        <span className="ui:truncate">{actorText(e.actor)}</span>
        {e.actor.type === "api_key" ? (
          <Badge variant="outline">API key</Badge>
        ) : null}
      </span>
    ),
  },
  {
    id: "action",
    header: "Action",
    width: "lg",
    cell: (e) => <Badge>{e.action_label}</Badge>,
  },
  {
    id: "target",
    header: "Target",
    priority: 2,
    cell: (e) => (
      <span className="ui:block ui:truncate">
        {e.target.name || e.target.id || e.target.type}
      </span>
    ),
  },
  {
    id: "changed",
    header: "What changed",
    priority: 3,
    cell: (e) => (
      <span className="ui:block ui:truncate ui:text-muted-foreground">
        {changeLine(e)}
      </span>
    ),
  },
];

/** Hands the CSV to the browser as a download. */
function saveFile({ blob, filename }: AuditExport): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function reportExportFailure(error: unknown): void {
  const apiError = toApiError(error);
  if (apiError.status === TOO_LARGE) {
    toast.error("Too many events to export", {
      description:
        "More than 10,000 events match. Narrow the date range or the filters, then export again.",
      requestId: apiError.requestId,
    });
    return;
  }
  toast.error("Could not export the audit log", {
    description: apiError.message,
    requestId: apiError.requestId,
  });
}

function EmptyMessage({
  text,
  onClear,
}: Readonly<{ text: string; onClear?: () => void }>): JSX.Element {
  return (
    <div
      className="ui:flex ui:flex-col ui:items-center ui:gap-3 ui:p-12 ui:text-center"
      data-testid={STATE_TEST_IDS.empty}
    >
      <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
        {text}
      </p>
      {onClear ? (
        <Button variant="outline" onClick={onClear}>
          Clear filters
        </Button>
      ) : null}
    </div>
  );
}

/**
 * Goes back to page 1 when the page is past the end. A child, so its effect
 * runs inside the list's correction window and replaces the history entry:
 * pushed, Back would land on the page past the end again.
 */
function PageReset({
  pastEnd,
  setPage,
}: Readonly<{ pastEnd: boolean; setPage: (page: number) => void }>): null {
  useEffect(() => {
    if (pastEnd) {
      setPage(1);
    }
  }, [pastEnd, setPage]);
  return null;
}

const isForbidden = (error: unknown): boolean =>
  error instanceof ApiError && error.kind === "forbidden";

function AuditLog(): JSX.Element {
  const list = useListState(AUDIT_LIST);
  const { search, filters, page, pageSize } = list.state;
  // One clock per visit, so the range's start, and with it the query key, holds still.
  const [now] = useState(Date.now);
  const range = filters.range[0];
  const auditFilters: AuditFilters = {
    actions: filters.action,
    actor: filters.actor[0],
    from: rangeStart(range, now),
    search,
  };
  const events = useQuery(
    auditQueries.page({ ...auditFilters, page, pageSize }),
  );
  const actions = useQuery(auditQueries.actions());
  const actors = useQuery(auditQueries.actors());
  const exportCsv = useMutation({
    mutationFn: (current: AuditFilters) => exportAuditEvents(current),
    meta: { notify: false },
    onSuccess: saveFile,
    onError: reportExportFailure,
  });

  // A page past the end is a 404 with no count to correct it by: start again.
  const pastEnd =
    events.error instanceof ApiError &&
    events.error.kind === "not_found" &&
    page > 1;

  const options = useMemo(
    () => ({
      action: (actions.data ?? []).map((a) => ({
        value: a.key,
        label: a.label,
      })),
      // One option per e-mail: the filter matches on it, and keys share a service account's.
      actor: [
        ...new Map(
          (actors.data ?? [])
            .filter((a) => a.email)
            .map((a) => [a.email, { value: a.email, label: a.email }]),
        ).values(),
      ],
    }),
    [actions.data, actors.data],
  );

  if (isForbidden(events.error)) {
    return <NoPermission />;
  }

  const data = events.data;
  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="platform-audit">
      <PageReset pastEnd={pastEnd} setPage={list.setPage} />
      <DataTable
        label="Audit events"
        testIdPrefix="audit-events"
        columns={COLUMNS}
        rows={data?.results ?? []}
        getRowId={(e) => e.id}
        getRowLabel={(e) => `${e.action_label} by ${actorText(e.actor)}`}
        renderExpanded={(e) => <EventDetail event={e} />}
        loading={events.isPending}
        error={
          events.isError && !pastEnd
            ? {
                title: "Could not load the audit log",
                message: events.error.message,
                onRetry: () => void events.refetch(),
              }
            : null
        }
        filtered={list.isFiltered}
        pagination={{
          mode: "server",
          page,
          pageSize,
          total: data?.count ?? 0,
          onPageChange: list.setPage,
          onPageSizeChange: list.setPageSize,
          pageSizeOptions: list.config.pageSizes,
        }}
        toolbar={
          <ListToolbar
            list={list}
            label={LABEL}
            searchPlaceholder="Search people, keys or groups"
            options={options}
            actions={
              <>
                {data ? (
                  <span
                    className="ui:text-body-small ui:text-muted-foreground"
                    data-testid="audit-count"
                  >
                    {countLine(data.count, range)}
                  </span>
                ) : null}
                <Button
                  variant="outline"
                  leadingIcon={Download}
                  loading={exportCsv.isPending}
                  onClick={() => exportCsv.mutate(auditFilters)}
                >
                  Export CSV
                </Button>
              </>
            }
          />
        }
        empty={<EmptyMessage text="No events in this range." />}
        noResults={
          <EmptyMessage
            text="No events match these filters."
            onClear={list.clear}
          />
        }
        footer={
          data ? (
            <p
              className="ui:m-0 ui:px-4 ui:py-3 ui:text-body-small ui:text-muted-foreground"
              data-testid="audit-retention"
            >
              {retentionNote(data.retention_days)}
            </p>
          ) : null
        }
      />
    </div>
  );
}

/** Platform → Audit log: who changed what on the platform, and when. */
export function AuditLogTab(): JSX.Element {
  const session = useSession();
  if (!isAdmin(session)) {
    return <NoPermission />;
  }
  return <AuditLog />;
}
