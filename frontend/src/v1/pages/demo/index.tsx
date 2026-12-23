/*
 * Development-only demo pages that prove the version switch (UN-4271). They
 * ship in every build but are reachable only with VITE_V1_DEV_ROUTES=true.
 * DemoReviewPage stands in for Human Review: its "Switch to old version"
 * control is the shape of the one P6-T07 builds. DemoPage also lists the
 * organisation's LLM adapters, the sample of the data layer (UN-4313).
 * DemoLlmWhispererPage, cloud only, renders in the LLMWhisperer shell.
 */

import {
  keepPreviousData,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import {
  type ResourceCreateDialogProps,
  ResourceList,
} from "@v1/components/patterns/resource-list";
import type { DataTableColumn } from "@v1/components/ui/data-table";
import {
  Dialog,
  DialogBody,
  DialogCancel,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from "@v1/components/ui/dialog";
import {
  defineListState,
  ListToolbar,
  toOrdering,
  useListState,
} from "@v1/components/ui/list-toolbar";
import { DrawerSection } from "@v1/components/ui/overlay";
import { type Adapter, adapterQueries } from "@v1/services/adapters";
import { http, orgPath } from "@v1/services/http";
import { ContextBar, TabBar } from "@v1/shell";
import { useOldVersionStore } from "@v1/stores/oldVersion";
import { type JSX, useState } from "react";
import {
  useMatch,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";

function LlmAdapters(): JSX.Element {
  const adapters = useQuery(adapterQueries.list({ adapterType: "LLM" }));
  return (
    <QueryView query={adapters}>
      {(rows) =>
        rows.length === 0 ? (
          <p className="ui:text-body-small">No LLM adapters yet.</p>
        ) : (
          <ul className="ui:flex ui:flex-col ui:gap-1">
            {rows.map((row) => (
              <li key={row.id}>{row.adapter_name}</li>
            ))}
          </ul>
        )
      }
    </QueryView>
  );
}

// [TEMP] UN-4319 dev preview: the resource list over the real adapter API.
const ADAPTER_LIST = defineListState({
  sorts: [
    { columnId: "name", label: "Name" },
    { columnId: "modified", label: "Last modified" },
  ],
  pageSizes: [5, 10, 25],
});
const ORDERING = { name: "adapter_name", modified: "modified_at" };

type AdapterPageRows = Readonly<{ count: number; results: Adapter[] }>;

const ADAPTER_COLUMNS: readonly DataTableColumn<Adapter>[] = [
  {
    id: "name",
    header: "Name",
    sortKey: "adapter_name",
    priority: 1,
    cell: (r) => r.adapter_name,
  },
  { id: "provider", header: "Provider", cell: (r) => r.adapter_id },
  {
    id: "modified",
    header: "Last modified",
    sortKey: "modified_at",
    cell: (r) => new Date(r.modified_at).toLocaleString(),
  },
];

function PreviewCreateDialog({
  open,
  onOpenChange,
}: ResourceCreateDialogProps): JSX.Element {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader title="New LLM profile" />
        <DialogBody>
          Dev preview: the page's create dialog opens here.
        </DialogBody>
        <DialogFooter>
          <DialogCancel>Close</DialogCancel>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function AdapterResourceList(): JSX.Element {
  const list = useListState(ADAPTER_LIST);
  const client = useQueryClient();
  const [params] = useSearchParams();
  const access = (params.get("access") ?? "full") as
    | "full"
    | "read-only"
    | "none";
  const { search, sort, page, pageSize } = list.state;
  const query = useQuery({
    queryKey: ["v1-preview-adapters", search, sort, page, pageSize],
    queryFn: async ({ signal }) => {
      const { data } = await http.get<AdapterPageRows>(orgPath("/adapter/"), {
        params: {
          adapter_type: "LLM",
          search: search || undefined,
          ordering: toOrdering(sort, ORDERING),
          page,
          page_size: pageSize,
        },
        signal,
      });
      return data;
    },
    placeholderData: keepPreviousData,
  });
  return (
    <ResourceList<Adapter>
      title="LLM profiles"
      contextBar={ContextBar}
      noun="LLM profile"
      list={list}
      data={{
        status: query.status,
        rows: query.data?.results,
        total: query.data?.count,
        error: query.error?.message,
        refetch: () => void query.refetch(),
      }}
      paging={{ mode: "server" }}
      access={access}
      columns={ADAPTER_COLUMNS}
      getRowId={(r) => r.id}
      getRowLabel={(r) => r.adapter_name}
      rowActions={(r) => [
        {
          id: "copy",
          label: "Copy id",
          changes: false,
          onSelect: () => void navigator.clipboard?.writeText(r.id),
        },
      ]}
      bulkActions={({ selectedIds }) => (
        <span data-testid="preview-bulk">{selectedIds.length} selected</span>
      )}
      drawer={{
        title: (r) => r.adapter_name,
        content: (r) => (
          <DrawerSection title="Details">
            <p>Provider: {r.adapter_id}</p>
            <p>Id: {r.id}</p>
          </DrawerSection>
        ),
        rowQuery: (id) => ({
          queryKey: ["v1-preview-adapter", id],
          queryFn: async ({ signal }) =>
            (await http.get<Adapter>(orgPath(`/adapter/${id}/`), { signal }))
              .data,
          retry: false,
        }),
      }}
      create={{ dialog: (p) => <PreviewCreateDialog {...p} /> }}
      remove={{
        confirm: () => ({
          description: "Workflows using this profile stop working.",
        }),
        run: async (r) => {
          await http.delete(orgPath(`/adapter/${r.id}/`));
          await client.invalidateQueries({ queryKey: ["v1-preview-adapters"] });
        },
      }}
      empty={{
        title: "No LLM profiles yet",
        description: "Add one to use it in a workflow.",
      }}
      toolbar={
        <ListToolbar
          list={list}
          label="LLM profiles"
          searchPlaceholder="Search profiles by name"
        />
      }
    />
  );
}

export function DemoPage(): JSX.Element {
  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="v1-demo">
      <AdapterResourceList />
      <section className="ui:flex ui:flex-col ui:gap-2 ui:px-8">
        <h2 className="ui:text-section-title">LLM adapters</h2>
        <LlmAdapters />
      </section>
    </div>
  );
}

const REVIEW_TABS = [
  { value: "queue", label: "Queue" },
  { value: "details", label: "Details" },
] as const;

export function DemoReviewPage(): JSX.Element {
  // useParams decodes, so encode again to keep e.g. `a%2Fb` one segment.
  const org = encodeURIComponent(useParams().orgName ?? "");
  const navigate = useNavigate();
  // The tab is the route: /details is Details, the page's own URL is Queue.
  const tab = useMatch("/:orgName/v1-demo-review/details/*")
    ? "details"
    : "queue";
  const setOldVersion = useOldVersionStore((s) => s.setOldVersion);
  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="v1-demo-review">
      <ContextBar
        title="v1 demo review"
        back={{ to: `/${org}/v1-demo`, label: "Back to v1 demo page" }}
      />
      <TabBar
        label="Review views"
        tabs={REVIEW_TABS}
        value={tab}
        onValueChange={(next) =>
          navigate(
            next === "details"
              ? `/${org}/v1-demo-review/details`
              : `/${org}/v1-demo-review`,
          )
        }
      />
      <p className="ui:text-body-small">
        {tab === "details" ? "Review details" : "Review queue"}
      </p>
      <div>
        <button type="button" onClick={() => setOldVersion(true)}>
          Switch to old version
        </button>
      </div>
    </div>
  );
}

const RESULT_TABS = [
  { value: "text", label: "Extracted text" },
  { value: "confidence", label: "Confidence" },
  { value: "raw", label: "Raw response" },
] as const;

export function DemoLlmWhispererPage(): JSX.Element {
  const org = encodeURIComponent(useParams().orgName ?? "");
  const [tab, setTab] = useState<string>(RESULT_TABS[0].value);
  const label = RESULT_TABS.find((t) => t.value === tab)?.label;
  return (
    <div className="ui:flex ui:flex-col ui:gap-4">
      <ContextBar
        title="Sample_Acord_Form.pdf"
        back={{
          to: `/llm-whisperer/${org}/playground`,
          label: "Back to Playground",
        }}
        subtitle={<span>2 pages</span>}
      />
      <TabBar
        label="Result views"
        tabs={RESULT_TABS}
        value={tab}
        onValueChange={setTab}
      />
      <p className="ui:text-body-small" data-testid="v1-demo-llmw">
        LLMWhisperer demo page: {label}
      </p>
    </div>
  );
}
