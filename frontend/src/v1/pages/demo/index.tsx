/*
 * Development-only demo pages that prove the version switch (UN-4271). They
 * ship in every build but are reachable only with VITE_V1_DEV_ROUTES=true.
 * DemoReviewPage stands in for Human Review: its "Switch to old version"
 * control is the shape of the one P6-T07 builds. DemoPage also lists the
 * organisation's LLM adapters, the sample of the data layer (UN-4313).
 * DemoLlmWhispererPage, cloud only, renders in the LLMWhisperer shell.
 */

import { useQuery } from "@tanstack/react-query";
import {
  ProfileList,
  type ProfileTarget,
} from "@v1/components/patterns/profile-flow";
import { QueryView } from "@v1/components/patterns/QueryView";
import type { ResourceContextBarProps } from "@v1/components/patterns/resource-list";
import { adapterQueries } from "@v1/services/adapters";
import { ContextBar, TabBar } from "@v1/shell";
import { useOldVersionStore } from "@v1/stores/oldVersion";
import { type JSX, useState } from "react";
import { useMatch, useNavigate, useParams } from "react-router-dom";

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

// Every settings list's target, so the flow can be tried on each. Each list
// keeps its own URL parameters, as they share the page.
const PROFILE_LISTS: readonly Readonly<{
  title: string;
  target: ProfileTarget;
  prefix: string;
}>[] = [
  {
    title: "LLMs",
    target: { kind: "adapter", adapterType: "LLM" },
    prefix: "llm.",
  },
  {
    title: "Embedding",
    target: { kind: "adapter", adapterType: "EMBEDDING" },
    prefix: "embedding.",
  },
  {
    title: "Vector DBs",
    target: { kind: "adapter", adapterType: "VECTOR_DB" },
    prefix: "vectordb.",
  },
  {
    title: "Text extractors",
    target: { kind: "adapter", adapterType: "X2TEXT" },
    prefix: "x2text.",
  },
  {
    title: "OCR",
    target: { kind: "adapter", adapterType: "OCR" },
    prefix: "ocr.",
  },
  { title: "Connectors", target: { kind: "connector" }, prefix: "connector." },
];

/** Several lists share the page, so each takes a section heading, not the page's h1. */
function SectionBar({ title, actions }: ResourceContextBarProps): JSX.Element {
  return (
    <div className="ui:flex ui:items-center ui:justify-between ui:gap-4 ui:px-8">
      <h2 className="ui:text-section-title">{title}</h2>
      {actions}
    </div>
  );
}

/** Every kind's list on one page, until the settings list pages register. */
function DemoProfilesPage(): JSX.Element {
  return (
    <div
      className="ui:flex ui:flex-col ui:gap-8"
      data-testid="v1-demo-profiles"
    >
      <ContextBar title="Profile flows" />
      {PROFILE_LISTS.map(({ title, target, prefix }) => (
        <ProfileList
          key={title}
          title={title}
          target={target}
          prefix={prefix}
          contextBar={SectionBar}
        />
      ))}
    </div>
  );
}

export function DemoPage(): JSX.Element {
  // Preview only: /v1-demo itself opens the profile flows too.
  const onProfiles = useMatch("/:orgName/v1-demo/profiles");
  const onDemo = useMatch("/:orgName/v1-demo");
  if (onProfiles || onDemo) {
    return <DemoProfilesPage />;
  }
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
