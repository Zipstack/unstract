import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http as mock,
  mockApi,
} from "@v1/test";
import {
  type AuditRequests,
  auditActionFixtures,
  auditActorFixtures,
  auditHandlers,
} from "@v1/test/fixtures/audit";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  auditKeys,
  exportAuditEvents,
  listAuditActions,
  listAuditActors,
  listAuditEvents,
} from "./audit";
import { setOrganizationId } from "./context";

const seen: AuditRequests = { events: [], exports: [] };

beforeEach(() => {
  setOrganizationId(DEFAULT_SESSION.organization.id);
  seen.events = [];
  seen.exports = [];
  mockApi(...auditHandlers(DEFAULT_SESSION, seen));
});
afterEach(() => setOrganizationId(null));

describe("listAuditEvents", () => {
  it("repeats action, sends the other filters by the backend's names, and pages", async () => {
    const page = await listAuditEvents({
      actions: ["member.removed", "key.rotated"],
      actor: "a@b.co",
      from: "2026-09-01T00:00:00.000Z",
      to: "2026-09-30T00:00:00.000Z",
      search: "kevin",
      page: 2,
      pageSize: 25,
    });
    expect(page.retention_days).toBe(365);
    const [query] = seen.events;
    expect(query.getAll("action")).toEqual(["member.removed", "key.rotated"]);
    expect(Object.fromEntries(query)).toMatchObject({
      actor: "a@b.co",
      from: "2026-09-01T00:00:00.000Z",
      to: "2026-09-30T00:00:00.000Z",
      search: "kevin",
      page: "2",
      page_size: "25",
    });
  });

  it("leaves out filters that are empty", async () => {
    await listAuditEvents({ actions: [], search: "", page: 1, pageSize: 50 });
    expect([...seen.events[0].keys()]).toEqual(["page", "page_size"]);
  });
});

describe("vocabulary", () => {
  it("lists the actions and the actors", async () => {
    await expect(listAuditActions()).resolves.toEqual(auditActionFixtures);
    await expect(listAuditActors()).resolves.toEqual(auditActorFixtures);
  });
});

describe("exportAuditEvents", () => {
  it("downloads the CSV for the same filters, named as the server names it", async () => {
    const file = await exportAuditEvents({ actions: ["key.rotated"] });
    expect(file.filename).toBe("platform_audit_20260915_114200.csv");
    expect(await file.blob.text()).toBe("occurred_at,actor_type\n");
    expect(seen.exports[0].getAll("action")).toEqual(["key.rotated"]);
  });

  it("falls back to a fixed name without a Content-Disposition", async () => {
    mockApi(
      mock.get(apiPath(DEFAULT_SESSION, "/platform/audit/export/"), () =>
        HttpResponse.text("x", { headers: { "Content-Type": "text/csv" } }),
      ),
    );
    const file = await exportAuditEvents({});
    expect(file.filename).toBe("platform_audit.csv");
  });

  it("rejects a 413 with its status and the server's detail", async () => {
    mockApi(
      mock.get(apiPath(DEFAULT_SESSION, "/platform/audit/export/"), () =>
        HttpResponse.json(
          {
            type: "client_error",
            errors: [{ code: "export_too_large", detail: "Narrow it." }],
          },
          { status: 413 },
        ),
      ),
    );
    await expect(exportAuditEvents({})).rejects.toMatchObject({
      status: 413,
      message: "Narrow it.",
    });
  });
});

describe("auditKeys", () => {
  it("scopes every key to the organisation", () => {
    expect(auditKeys.actions()).toEqual(["org-1", "audit", "list", "actions"]);
    expect(auditKeys.page({ page: 1, pageSize: 25 })[0]).toBe("org-1");
  });
});
