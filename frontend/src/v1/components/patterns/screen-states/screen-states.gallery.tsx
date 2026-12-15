import { FileText, Plus } from "lucide-react";
import type { JSX, ReactElement, ReactNode } from "react";
import { EmptyState, NoResults } from "./EmptyState";
import { ErrorPanel, ErrorState } from "./ErrorState";
import { LoadingCards, LoadingDetail, LoadingTable } from "./Loading";
import { NoPermission } from "./NoPermission";

/*
 * Every screen state and variant, each inside a page frame (main's padding on
 * the page background), for the component gallery. markup.test.tsx renders
 * each one, snapshots its markup and runs the accessibility scan on it in
 * Light, Dark and Unstract.
 */

export type GalleryEntry = Readonly<{ name: string; element: ReactElement }>;

const noop = (): void => undefined;

function PageFrame({
  children,
}: Readonly<{ children: ReactNode }>): JSX.Element {
  return (
    <div className="ui:flex ui:flex-col ui:gap-4 ui:bg-background ui:px-8 ui:py-6">
      {children}
    </div>
  );
}

const framed = (name: string, element: ReactNode): GalleryEntry => ({
  name,
  element: <PageFrame>{element}</PageFrame>,
});

const PROJECTS_BODY =
  "A Prompt Studio project is where you write prompts against a document, compare model output, and export the result as a tool.";

export const SCREEN_STATES_GALLERY: readonly GalleryEntry[] = [
  framed(
    "loading table",
    <LoadingTable label="Loading projects" rows={3} columns={2} />,
  ),
  framed("loading cards", <LoadingCards label="Loading connectors" />),
  framed(
    "loading detail",
    <LoadingDetail label="Loading the deployment" sections={2} />,
  ),
  framed(
    "empty, one action",
    <EmptyState
      icon={FileText}
      title="No projects yet"
      description={PROJECTS_BODY}
      action={{ label: "New Project", icon: Plus, onSelect: noop }}
    />,
  ),
  framed(
    "empty, with a secondary action",
    <EmptyState
      icon={FileText}
      title="No projects yet"
      description={PROJECTS_BODY}
      action={{ label: "New Project", icon: Plus, onSelect: noop }}
      secondaryAction={{ label: "Import Project", onSelect: noop }}
    />,
  ),
  framed(
    "empty, no action",
    <EmptyState
      icon={FileText}
      title="No projects yet"
      description="An admin creates projects for this organisation."
    />,
  ),
  framed(
    "no results",
    <NoResults
      title="No projects match"
      description="Nothing matches “invoice”. Try another word or clear the search."
      onClear={noop}
    />,
  ),
  framed(
    "error inline",
    <>
      <ErrorState
        title="We couldn't load the run history"
        requestId="req-42"
        onRetry={noop}
      />
      <p className="ui:m-0 ui:text-body ui:text-foreground">
        The content the error concerns sits below it.
      </p>
    </>,
  ),
  framed(
    "error inline, detail and request id",
    <ErrorState
      title="We couldn't save the draft"
      requestId="req-43"
      retryLabel="Save again"
      onRetry={noop}
    >
      Your changes are still on this page.
    </ErrorState>,
  ),
  framed(
    "error inline, detail, no request id",
    <ErrorState
      title="We couldn't save the draft"
      retryLabel="Save again"
      onRetry={noop}
    >
      Your changes are still on this page.
    </ErrorState>,
  ),
  framed(
    "error inline, no detail or request id",
    <ErrorState title="We couldn't load the run history" onRetry={noop} />,
  ),
  framed(
    "error panel",
    <ErrorPanel
      title="We couldn't load your projects"
      description="The server did not answer. Check your connection, then try again."
      requestId="req-42"
      onRetry={noop}
    />,
  ),
  framed("no permission", <NoPermission />),
  framed(
    "no permission, custom copy",
    <NoPermission
      title="Only admins can see billing"
      description="Ask an admin of this organisation to change the plan."
    />,
  ),
];
