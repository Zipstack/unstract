import { CopyButton, InlineCode } from "@v1/components/ui/code";
import { KeyValueList } from "@v1/components/ui/display";
import type { AuditEvent } from "@v1/services/audit";
import type { JSX } from "react";
import {
  actorText,
  actorTypeText,
  changeRows,
  formatFull,
  valueText,
} from "./model";

function Changes({ event }: Readonly<{ event: AuditEvent }>): JSX.Element {
  const rows = changeRows(event.changes);
  if (rows.length === 0) {
    return <span>No field changes recorded</span>;
  }
  return (
    <ul className="ui:m-0 ui:flex ui:list-none ui:flex-col ui:gap-1 ui:p-0">
      {rows.map(({ field, before, after }) => (
        <li key={field} className="ui:break-words">
          <InlineCode variant="plain">{field}</InlineCode>
          {": "}
          {before === undefined ? null : <span>{before}</span>}
          {before !== undefined && after !== undefined ? " → " : null}
          {after === undefined ? (
            <span className="ui:text-muted-foreground"> (removed)</span>
          ) : (
            <span>{after}</span>
          )}
        </li>
      ))}
    </ul>
  );
}

/** A row's full record, under it in the table: everything the event holds. */
export function EventDetail({
  event,
}: Readonly<{ event: AuditEvent }>): JSX.Element {
  const { actor, target } = event;
  const who = actorText(actor);
  return (
    <div className="ui:px-4 ui:py-3" data-testid="audit-event-detail">
      <KeyValueList
        items={[
          { label: "When", value: formatFull(event.occurred_at) },
          {
            label: "Who",
            value:
              actor.email && actor.email !== who
                ? `${who} (${actor.email})`
                : who,
          },
          { label: "Actor type", value: actorTypeText(actor) },
          {
            label: "Action",
            value: (
              <span>
                {event.action_label}{" "}
                <InlineCode variant="plain">{event.action}</InlineCode>
              </span>
            ),
          },
          {
            label: "Target",
            value: (
              <span>
                {target.name || valueText(target.name)}{" "}
                <span className="ui:text-muted-foreground">
                  {target.type}
                  {target.id ? ` · ${target.id}` : ""}
                </span>
              </span>
            ),
          },
          { label: "Changes", value: <Changes event={event} /> },
          {
            label: "Request id",
            value: (
              <span className="ui:inline-flex ui:items-center ui:gap-2">
                <InlineCode variant="plain">{event.request_id}</InlineCode>
                <CopyButton text={event.request_id} label="Copy request id" />
              </span>
            ),
          },
        ]}
      />
    </div>
  );
}
