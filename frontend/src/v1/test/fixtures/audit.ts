/* Fixtures for services/audit, typed against its contract (frame P31's rows). */

import type {
  AuditAction,
  AuditActor,
  AuditEvent,
  AuditEventPage,
} from "@v1/services/audit";
import { apiPath, HttpResponse, http, type TestSession } from "@v1/test";

const user = (email: string, name = ""): AuditActor => ({
  id: 1,
  email,
  name,
  type: "user",
  key_id: "",
  key_name: "",
});

const KEY_ACTOR: AuditActor = {
  id: 9,
  email: "service-account@zipstack.com",
  name: "ci-deploy",
  type: "api_key",
  key_id: "k-1",
  key_name: "ci-deploy",
};

const SYSTEM_ACTOR: AuditActor = {
  id: null,
  email: "",
  name: "",
  type: "system",
  key_id: "",
  key_name: "",
};

export const auditActionFixtures = [
  {
    key: "default_profile.changed",
    label: "Default changed",
    category: "defaults",
  },
  { key: "group.created", label: "Group created", category: "groups" },
  { key: "key.revoked", label: "Key revoked", category: "keys" },
  { key: "key.rotated", label: "Key rotated", category: "keys" },
  { key: "member.invited", label: "Member invited", category: "members" },
  { key: "member.removed", label: "Member removed", category: "members" },
  { key: "member.role_changed", label: "Role changed", category: "members" },
] satisfies AuditAction[];

export const auditEventFixtures = [
  {
    id: "e1",
    occurred_at: "2026-09-15T11:42:00Z",
    actor: user("tanushree@zipstack.com", "Tanushree"),
    action: "member.role_changed",
    action_label: "Role changed",
    target: { type: "member", id: "57", name: "kevin@zipstack.com" },
    summary: "unstract_user → unstract_admin",
    changes: {
      before: { role: "unstract_user" },
      after: { role: "unstract_admin" },
    },
    request_id: "6c1f0f2e-8d0e-4b8e-9a51-1b2f3e4d5c6a",
  },
  {
    id: "e2",
    occurred_at: "2026-09-14T18:20:00Z",
    actor: KEY_ACTOR,
    action: "key.rotated",
    action_label: "Key rotated",
    target: { type: "platform_api_key", id: "k-2", name: "hari-api-full" },
    summary: "",
    changes: {},
    request_id: "1b2c3d4e-0000-4000-8000-000000000002",
  },
  {
    id: "e3",
    occurred_at: "2026-09-12T09:05:00Z",
    actor: user("shuveb@zipstack.com"),
    action: "member.removed",
    action_label: "Member removed",
    target: { type: "member", id: "", name: "dev-contractor@zipstack.com" },
    summary: "was unstract_user",
    changes: { before: { role: "unstract_user" } },
    request_id: "1b2c3d4e-0000-4000-8000-000000000003",
  },
  {
    id: "e4",
    occurred_at: "2026-09-11T16:33:00Z",
    actor: SYSTEM_ACTOR,
    action: "default_profile.changed",
    action_label: "Default changed",
    target: { type: "default_profile", id: "3", name: "Default LLM" },
    summary: "",
    changes: {
      before: { llm: "Sonnet 5 bedrock" },
      after: { llm: "gpt 5.6_openai", tags: ["a", "b"] },
    },
    request_id: "1b2c3d4e-0000-4000-8000-000000000004",
  },
] satisfies AuditEvent[];

export const auditActorFixtures = [
  user("shuveb@zipstack.com"),
  user("tanushree@zipstack.com", "Tanushree"),
  KEY_ACTOR,
] satisfies AuditActor[];

export type AuditRequests = {
  /** Every events request's query, in order. */
  events: URLSearchParams[];
  exports: URLSearchParams[];
};

export type AuditHandlerOptions = Readonly<{
  events?: readonly AuditEvent[];
  /** `count` when it differs from the rows returned. */
  count?: number;
  retentionDays?: number;
}>;

/**
 * Answers the four audit endpoints with the fixtures (unfiltered: the
 * backend filters), and records each events and export request's query.
 */
export function auditHandlers(
  session: TestSession,
  seen: AuditRequests = { events: [], exports: [] },
  {
    events = auditEventFixtures,
    count,
    retentionDays = 365,
  }: AuditHandlerOptions = {},
) {
  return [
    http.get(apiPath(session, "/platform/audit/"), ({ request }) => {
      seen.events.push(new URL(request.url).searchParams);
      return HttpResponse.json<AuditEventPage>({
        count: count ?? events.length,
        next: null,
        previous: null,
        retention_days: retentionDays,
        results: events,
      });
    }),
    http.get(apiPath(session, "/platform/audit/actions/"), () =>
      HttpResponse.json(auditActionFixtures),
    ),
    http.get(apiPath(session, "/platform/audit/actors/"), () =>
      HttpResponse.json(auditActorFixtures),
    ),
    http.get(apiPath(session, "/platform/audit/export/"), ({ request }) => {
      seen.exports.push(new URL(request.url).searchParams);
      return new HttpResponse("occurred_at,actor_type\n", {
        headers: {
          "Content-Type": "text/csv; charset=utf-8",
          "Content-Disposition":
            'attachment; filename="platform_audit_20260915_114200.csv"',
        },
      });
    }),
  ];
}
