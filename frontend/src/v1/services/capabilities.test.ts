import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  mockApi,
} from "@v1/test";
import { afterEach, beforeEach, expect, it } from "vitest";
import {
  type CapabilityDetail,
  capabilityQueries,
  listCapabilities,
  updateCapabilities,
} from "./capabilities";
import { setOrganizationId } from "./context";

const URL = apiPath(DEFAULT_SESSION, "/organization/capabilities/");

beforeEach(() => setOrganizationId(DEFAULT_SESSION.organization.id));
afterEach(() => setOrganizationId(null));

it("lists the capabilities in the current organisation, keyed by it", async () => {
  const capabilities = [{ key: "create_connectors", allowed_for_me: true }];
  mockApi(http.get(URL, () => HttpResponse.json({ capabilities })));
  expect(await listCapabilities()).toEqual(capabilities);
  expect(capabilityQueries.list().queryKey).toEqual([
    DEFAULT_SESSION.organization.id,
    "capabilities",
  ]);
});

it("rejects a reply that carries no capabilities", async () => {
  mockApi(http.get(URL, () => HttpResponse.json({ html: true })));
  await expect(listCapabilities()).rejects.toThrow(/carried no capabilities/);
});

it("sends a change and answers every row", async () => {
  const sent: unknown[] = [];
  const rows: CapabilityDetail[] = [
    {
      key: "create_connectors",
      allowed_for_me: true,
      label: "Create connectors",
      description: "Add new source and destination connectors.",
      setting: "any_member",
      configurable: true,
    },
  ];
  mockApi(
    http.patch(URL, async ({ request }) => {
      sent.push(await request.json());
      return HttpResponse.json({ capabilities: rows });
    }),
  );
  expect(await updateCapabilities({ create_connectors: "any_member" })).toEqual(
    rows,
  );
  expect(sent).toEqual([{ create_connectors: "any_member" }]);
});

it("rejects a change whose reply carries no capabilities", async () => {
  mockApi(http.patch(URL, () => HttpResponse.json({})));
  await expect(
    updateCapabilities({ create_connectors: "admins_only" }),
  ).rejects.toThrow(/carried no capabilities/);
});
