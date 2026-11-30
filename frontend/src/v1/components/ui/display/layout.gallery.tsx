import { Button } from "@v1/components/ui/button";
import type { ReactElement } from "react";
import { Card, CardFooter, CardHeader, CardSection } from "./Card";
import { KeyValueList } from "./KeyValueList";
import { ScrollArea } from "./ScrollArea";
import { Separator } from "./Separator";
import { StatTile } from "./StatTile";

/*
 * Every variant of the layout display components, for the component gallery,
 * where each entry is shown in Light, Dark and Unstract. markup.test renders
 * each one and snapshots its markup.
 */

export type GalleryEntry = Readonly<{ name: string; element: ReactElement }>;

const PIPELINE_ITEMS = [
  { label: "Workflow", value: "invoice-etl" },
  { label: "Source", value: "Google Drive · /invoices" },
  { label: "Destination", value: "Postgres · finance.invoices" },
  { label: "Schedule", value: "Every day at 09:00" },
] as const;

const FILES = [
  "invoice_0001.pdf",
  "invoice_0002.pdf",
  "invoice_0003.pdf",
  "receipt_0418.png",
  "statement_nov.pdf",
  "invoice_0004.pdf",
  "invoice_0005.pdf",
  "receipt_0419.png",
] as const;

const cardEntries: GalleryEntry[] = [
  {
    name: "card header, sections and footer",
    element: (
      <Card>
        <CardHeader
          title="Invoice extraction"
          description="API deployment"
          actions={
            <Button variant="outline" size="xs">
              Open
            </Button>
          }
        />
        <CardSection>
          <KeyValueList items={PIPELINE_ITEMS.slice(0, 2)} />
        </CardSection>
        <CardSection>Endpoint ready for requests.</CardSection>
        <CardFooter>
          <span>Version 3</span>
          <span>Updated 2h ago</span>
        </CardFooter>
      </Card>
    ),
  },
  {
    name: "card title only, level 2",
    element: (
      <Card>
        <CardHeader title="Usage this month" level={2} />
        <CardSection>48,210 pages processed.</CardSection>
      </Card>
    ),
  },
  {
    name: "card without header",
    element: (
      <Card>
        <CardSection>A plain surface: no heading, so no section.</CardSection>
      </Card>
    ),
  },
];

const statEntries: GalleryEntry[] = [
  {
    name: "stat tile up, good",
    element: (
      <StatTile
        label="Pages processed"
        value="48,210"
        delta={{ value: "12.4%", direction: "up", good: "up" }}
        caption="vs last 7 days"
      />
    ),
  },
  {
    name: "stat tile down, good",
    element: (
      <StatTile
        label="Failed runs"
        value="37"
        delta={{ value: "3.1%", direction: "down", good: "down" }}
        caption="vs last 7 days"
      />
    ),
  },
  {
    name: "stat tile up, bad",
    element: (
      <StatTile
        label="Failed runs"
        value="52"
        delta={{ value: "8.0%", direction: "up", good: "down" }}
        caption="vs last 7 days"
      />
    ),
  },
  {
    name: "stat tile down, bad",
    element: (
      <StatTile
        label="Pages processed"
        value="31,004"
        delta={{ value: "20.2%", direction: "down", good: "up" }}
      />
    ),
  },
  {
    name: "stat tile flat",
    element: (
      <StatTile
        label="Active deployments"
        value="14"
        delta={{ value: "0%", direction: "flat", good: "up" }}
        caption="vs last 7 days"
      />
    ),
  },
  {
    name: "stat tile neutral delta",
    element: (
      <StatTile
        label="Average latency"
        value="1.8 s"
        delta={{ value: "0.2 s", direction: "up" }}
      />
    ),
  },
  {
    name: "stat tile value only",
    element: <StatTile label="Connectors" value="9" />,
  },
];

const keyValueEntries: GalleryEntry[] = [
  {
    name: "key value list",
    element: <KeyValueList items={PIPELINE_ITEMS} />,
  },
  {
    name: "key value list long and rich values",
    element: (
      <KeyValueList
        items={[
          {
            label: "Endpoint",
            value:
              "acme-corporation.invoice-extraction-with-a-very-long-name-that-has-no-spaces",
          },
          {
            label: "Description",
            value:
              "Extracts totals, line items and tax from supplier invoices, then writes them to the finance database for the monthly close.",
          },
          { label: "Owner", value: <strong>Finance team</strong> },
        ]}
      />
    ),
  },
];

const separatorEntries: GalleryEntry[] = [
  {
    name: "separator horizontal",
    element: (
      <div className="ui:flex ui:flex-col ui:gap-1.5 ui:text-caption">
        <span>Above</span>
        <Separator />
        <span>Below</span>
      </div>
    ),
  },
  {
    name: "separator vertical",
    element: (
      <div className="ui:flex ui:h-4 ui:items-center ui:gap-2 ui:text-caption">
        <span>Logs</span>
        <Separator orientation="vertical" />
        <span>Settings</span>
        <Separator orientation="vertical" />
        <span>Share</span>
      </div>
    ),
  },
  {
    name: "separator not decorative",
    element: (
      <div className="ui:flex ui:flex-col ui:gap-1.5 ui:text-caption">
        <span>Owned by you</span>
        <Separator decorative={false} />
        <span>Shared with you</span>
      </div>
    ),
  },
];

const scrollEntries: GalleryEntry[] = [
  {
    name: "scroll area vertical",
    element: (
      <ScrollArea
        label="Recent files"
        className="ui:h-28 ui:rounded-sm ui:border ui:border-border"
      >
        <ul className="ui:m-0 ui:flex ui:list-none ui:flex-col ui:gap-1.5 ui:p-2 ui:text-body-small">
          {FILES.map((file) => (
            <li key={file}>{file}</li>
          ))}
        </ul>
      </ScrollArea>
    ),
  },
  {
    name: "scroll area horizontal",
    element: (
      <ScrollArea
        label="File tags"
        orientation="horizontal"
        className="ui:w-64 ui:rounded-sm ui:border ui:border-border"
      >
        <div className="ui:flex ui:gap-3 ui:p-2 ui:text-body-small ui:whitespace-nowrap">
          {FILES.map((file) => (
            <span key={file}>{file}</span>
          ))}
        </div>
      </ScrollArea>
    ),
  },
  {
    name: "scroll area both",
    element: (
      <ScrollArea
        label="Raw output"
        orientation="both"
        className="ui:h-28 ui:w-64 ui:rounded-sm ui:border ui:border-border"
      >
        <div className="ui:p-2 ui:text-body-small ui:whitespace-nowrap">
          {FILES.map((file) => (
            <div key={file}>
              {`${file} · extracted 2025-11-28 09:12 · 14 pages · 3 tables · 212 fields`}
            </div>
          ))}
        </div>
      </ScrollArea>
    ),
  },
];

export const LAYOUT_GALLERY: readonly GalleryEntry[] = [
  ...cardEntries,
  ...statEntries,
  ...keyValueEntries,
  ...separatorEntries,
  ...scrollEntries,
];
