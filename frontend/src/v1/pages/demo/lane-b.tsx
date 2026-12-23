/*
 * TEST BRANCH ONLY, never merged: hosts the Lane B pieces whose real pages
 * are not merged yet, on real projects and the app's real run socket.
 */

import { useQuery } from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import { Button } from "@v1/components/ui/button";
import {
  Dropzone,
  type FileQueueItem,
  MultiFileQueue,
} from "@v1/components/ui/file-input";
import {
  DocumentsPanel,
  DocumentViewerPane,
  useDocumentSelection,
} from "@v1/pages/prompt-studio/documents";
import {
  CellRunState,
  CoverageCaption,
  cellRunStatus,
  computeCoverage,
  PromptRunProvider,
  type RunChannel,
  RunMetadata,
  RunStatusLine,
  SinglePassBanner,
  summarizePromptRun,
  usePromptRunActions,
} from "@v1/pages/prompt-studio/run";
import { SettingsTab } from "@v1/pages/prompt-studio/settings";
import { http, orgPath } from "@v1/services/http";
import { promptDocumentQueries } from "@v1/services/promptDocuments";
import { promptOutputQueries } from "@v1/services/promptOutputs";
import { promptProfileQueries } from "@v1/services/promptProfiles";
import { promptStudioToolQueries } from "@v1/services/promptStudioTool";
import { ContextBar, TabBar } from "@v1/shell";
import { usePromptRunStore } from "@v1/stores/promptRuns";
import {
  type ComponentType,
  type JSX,
  lazy,
  Suspense,
  useContext,
  useMemo,
  useRef,
  useState,
} from "react";
import { useParams, useSearchParams } from "react-router-dom";
// @ts-expect-error v0 helper without types
// biome-ignore lint/style/noRestrictedImports: test branch only; v1 has no real-time channel yet.
import { SocketContext } from "../../../helpers/SocketContext.jsx";

const TABS = [
  { value: "documents", label: "Documents (UN-4294)" },
  { value: "runs", label: "Runs (UN-4292)" },
  { value: "settings", label: "Settings (UN-4295)" },
  { value: "files", label: "File inputs (UN-4415)" },
  { value: "subscriptions", label: "Subscriptions (UN-4297)" },
] as const;

type SubscriptionsProps = Readonly<{
  canManageBilling: boolean;
  browseApisHref: string;
}>;
// Present only when the cloud overlay copied the plugin in.
const [loadSubscriptions] = Object.values(
  import.meta.glob<{ SubscriptionList: ComponentType<SubscriptionsProps> }>(
    "../../plugins/api-hub/subscriptions/SubscriptionList.tsx",
  ),
);
const Subscriptions = loadSubscriptions
  ? lazy(() =>
      loadSubscriptions().then((m) => ({ default: m.SubscriptionList })),
    )
  : null;

type ToolProps = Readonly<{ toolId: string }>;

function DocumentsTab({ toolId }: ToolProps): JSX.Element {
  const selection = useDocumentSelection(toolId, null);
  return (
    <div className="ui:grid ui:grid-cols-1 ui:gap-4 ui:xl:grid-cols-2">
      <DocumentsPanel
        toolId={toolId}
        onView={selection.select}
        onRemoved={selection.removed}
      />
      <DocumentViewerPane
        toolId={toolId}
        selectedId={selection.selectedId}
        onSelect={selection.select}
        onManageDocuments={() => undefined}
      />
    </div>
  );
}

function RunsTab({ toolId }: ToolProps): JSX.Element {
  const engine = usePromptRunActions();
  const entries = usePromptRunStore((s) => s.entries);
  const tool = useQuery(promptStudioToolQueries.detail(toolId));
  const docs = useQuery(promptDocumentQueries.list(toolId));
  const profiles = useQuery(promptProfileQueries.list(toolId));
  const outputs = useQuery(promptOutputQueries.list({ toolId }));
  const profile = profiles.data?.find((p) => p.is_default);
  const documents = (docs.data ?? []).map((d) => ({
    documentId: d.document_id,
    documentName: d.document_name,
  }));
  return (
    <QueryView query={tool}>
      {({ prompts, single_pass_extraction_mode: singlePass }) => {
        const ids = prompts
          .filter((p) => p.active !== false && p.prompt_type !== "NOTES")
          .map((p) => String(p.prompt_id));
        const coverage = computeCoverage({
          prompts: ids.map((promptId) => ({ promptId })),
          documents,
          rows: outputs.data ?? [],
          singlePass: false,
        });
        const run = (promptIds: readonly string[]) => {
          if (profile) {
            engine?.run({
              toolId,
              promptIds,
              profileIds: [profile.profile_id],
              documentIds: documents.map((d) => d.documentId),
            });
          }
        };
        const blocked = !engine || !profile || documents.length === 0;
        return (
          <div className="ui:flex ui:flex-col ui:gap-4">
            {singlePass === true ? <SinglePassBanner /> : null}
            <p className="ui:text-body-small">
              Default profile: {profile?.profile_name ?? "none"} ·{" "}
              {documents.length} documents · {ids.length} prompts. Runs call the
              real LLM.
            </p>
            <div>
              <Button
                disabled={blocked || ids.length === 0}
                onClick={() => run(ids)}
              >
                Run all
              </Button>
            </div>
            {ids.map((id, index) => (
              <section
                key={id}
                className="ui:rounded-lg ui:border ui:bg-card"
                aria-label={`Prompt ${index + 1}`}
              >
                <RunStatusLine
                  summary={summarizePromptRun(entries, id)}
                  onRetry={() => run([id])}
                  onOpenLogs={() => undefined}
                />
                <div className="ui:flex ui:items-center ui:gap-3 ui:p-3">
                  <h3>Prompt {index + 1}</h3>
                  <Button disabled={blocked} onClick={() => run([id])}>
                    Run
                  </Button>
                  {coverage.byPrompt[id] ? (
                    <CoverageCaption
                      coverage={coverage.byPrompt[id]}
                      onOpen={() => undefined}
                    />
                  ) : null}
                </div>
                {documents.map((d) => {
                  const row = outputs.data?.find(
                    (r) =>
                      r.prompt_id === id &&
                      r.document_manager === d.documentId &&
                      r.profile_manager === profile?.profile_id &&
                      !r.is_single_pass_extract,
                  );
                  return (
                    <div key={d.documentId} className="ui:border-t ui:p-3">
                      <p>
                        {d.documentName}: {row?.output ?? "no output yet"}
                      </p>
                      {profile ? (
                        <CellRunState
                          status={cellRunStatus(
                            entries,
                            id,
                            d.documentId,
                            profile.profile_id,
                          )}
                        />
                      ) : null}
                      {row ? (
                        <RunMetadata
                          tokens={row.token_usage.total_tokens}
                          seconds={null}
                          cost={row.token_usage.cost_in_dollars}
                        />
                      ) : null}
                    </div>
                  );
                })}
              </section>
            ))}
          </div>
        );
      }}
    </QueryView>
  );
}

function FilesTab(): JSX.Element {
  const [items, setItems] = useState<readonly FileQueueItem[]>([]);
  const next = useRef(0);
  return (
    <div className="ui:flex ui:max-w-2xl ui:flex-col ui:gap-4">
      <p className="ui:text-body-small">
        Files stay in this browser tab; nothing is uploaded here.
      </p>
      <Dropzone
        accept=".pdf"
        maxSize={1024 * 1024}
        description="Supports PDF · up to 1 MB"
        onFiles={(files, rejected) => {
          const add = (file: File, error?: string): FileQueueItem => ({
            id: `f${next.current++}`,
            name: file.name,
            size: file.size,
            status: error ? "failed" : "done",
            ...(error ? { error } : {}),
          });
          const added = [
            ...files.map((f) => add(f)),
            ...rejected.map((r) => add(r.file, r.reason)),
          ];
          setItems((all) => [...all, ...added]);
        }}
      />
      <MultiFileQueue
        aria-label="Files"
        items={items}
        onRemove={(id) => setItems((all) => all.filter((i) => i.id !== id))}
      />
    </div>
  );
}

type Project = Readonly<{ tool_id: string; tool_name: string }>;

function LaneB(): JSX.Element {
  const { orgName = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const canLeave = useRef<(() => Promise<boolean>) | null>(null);
  const projects = useQuery({
    queryKey: [orgName, "lane-b-projects"],
    queryFn: async ({ signal }) =>
      (await http.get<Project[]>(orgPath("/prompt-studio/"), { signal })).data,
  });
  const tab = params.get("tab") ?? "documents";
  const toolId = params.get("tool") ?? projects.data?.[0]?.tool_id;
  const go = async (key: "tab" | "tool", value: string) => {
    if (tab === "settings" && !((await canLeave.current?.()) ?? true)) {
      return;
    }
    canLeave.current = null;
    setParams((old) => {
      const copy = new URLSearchParams(old);
      copy.set(key, value);
      return copy;
    });
  };
  const needsProject = !["files", "subscriptions"].includes(tab);
  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="v1-lane-b">
      <ContextBar title="Lane B test page" />
      <TabBar
        label="Lane B tickets"
        tabs={TABS}
        value={tab}
        onValueChange={(value: string) => void go("tab", value)}
      />
      {needsProject ? (
        <label className="ui:text-body-small">
          Project{" "}
          <select
            value={toolId ?? ""}
            onChange={(event) => void go("tool", event.target.value)}
          >
            {(projects.data ?? []).map((p) => (
              <option key={p.tool_id} value={p.tool_id}>
                {p.tool_name}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {needsProject && !toolId ? (
        <p>
          {projects.isPending
            ? "Loading projects."
            : projects.isError
              ? "Could not load projects."
              : "No Prompt Studio project yet. Create one first."}
        </p>
      ) : null}
      {tab === "documents" && toolId ? (
        <DocumentsTab key={toolId} toolId={toolId} />
      ) : null}
      {tab === "runs" && toolId ? <RunsTab toolId={toolId} /> : null}
      {tab === "settings" && toolId ? (
        <SettingsTab
          toolId={toolId}
          onLeaveGuard={(check) => {
            canLeave.current = check;
          }}
        />
      ) : null}
      {tab === "files" ? <FilesTab /> : null}
      {tab === "subscriptions" ? (
        Subscriptions ? (
          <Suspense fallback={null}>
            <Subscriptions canManageBilling browseApisHref="/verticals" />
          </Suspense>
        ) : (
          <p>The API Hub plugin is not in this build.</p>
        )
      ) : null}
    </div>
  );
}

type Socket = Readonly<{
  on: (event: string, handler: (payload: unknown) => void) => void;
  off: (event: string, handler: (payload: unknown) => void) => void;
}>;

export function LaneBPage(): JSX.Element {
  const socket = useContext(SocketContext) as Socket | null | undefined;
  const channel = useMemo<RunChannel>(
    () => ({
      subscribe: (event, handler) => {
        socket?.on(event, handler);
        return () => socket?.off(event, handler);
      },
    }),
    [socket],
  );
  return (
    <PromptRunProvider channel={channel}>
      <LaneB />
    </PromptRunProvider>
  );
}
