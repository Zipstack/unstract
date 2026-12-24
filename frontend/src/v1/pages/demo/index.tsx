/*
 * Development-only demo pages that prove the version switch (UN-4271). They
 * ship in every build but are reachable only with VITE_V1_DEV_ROUTES=true.
 * DemoReviewPage stands in for Human Review: its "Switch to old version"
 * control is the shape of the one P6-T07 builds. DemoPage also lists the
 * organisation's LLM adapters, the sample of the data layer (UN-4313).
 * DemoLlmWhispererPage, cloud only, renders in the LLMWhisperer shell.
 */

import { useQuery } from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import { ShareAccessDialog } from "@v1/components/patterns/share-access";
import { Button } from "@v1/components/ui/button";
import { adapterQueries } from "@v1/services/adapters";
import { shareAdapters } from "@v1/services/sharing";
import { ContextBar, TabBar } from "@v1/shell";
import { useOldVersionStore } from "@v1/stores/oldVersion";
import { type JSX, useState } from "react";
import { useMatch, useNavigate, useParams } from "react-router-dom";

function LlmAdapters(): JSX.Element {
  const adapters = useQuery(adapterQueries.list({ adapterType: "LLM" }));
  const [sharing, setSharing] = useState<{ id: string; name: string } | null>(
    null,
  );
  return (
    <QueryView query={adapters}>
      {(rows) =>
        rows.length === 0 ? (
          <p className="ui:text-body-small">No LLM adapters yet.</p>
        ) : (
          <ul className="ui:flex ui:flex-col ui:gap-1">
            {rows.map((row) => (
              <li key={row.id} className="ui:flex ui:items-center ui:gap-3">
                {row.adapter_name}
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() =>
                    setSharing({ id: row.id, name: row.adapter_name })
                  }
                >
                  Share
                </Button>
              </li>
            ))}
            {sharing ? (
              <ShareAccessDialog
                open
                onOpenChange={(open) => {
                  if (!open) {
                    setSharing(null);
                  }
                }}
                adapter={shareAdapters.adapter}
                resourceId={sharing.id}
                resourceName={sharing.name}
                description="Co-owners can edit this profile and use it in their own workflows"
                orgShareDescription="Everyone can use the profile in a workflow · only co-owners can edit it"
                canEdit
              />
            ) : null}
          </ul>
        )
      }
    </QueryView>
  );
}

export function DemoPage(): JSX.Element {
  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="v1-demo">
      <ContextBar title="v1 demo page" />
      <section className="ui:flex ui:flex-col ui:gap-2">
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
