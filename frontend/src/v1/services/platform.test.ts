import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  mockApi,
} from "@v1/test";
import { describe, expect, it } from "vitest";
import {
  getDefaultProfiles,
  listAdapterProviders,
  listDefaultCandidates,
  setDefaultProfile,
} from "./defaults";
import { listMembers } from "./members";
import {
  getNotificationSettings,
  getOrganization,
  updateNotificationSettings,
} from "./organization";

const ORG = DEFAULT_SESSION.organization.id;
const at = (path: `/${string}`) => apiPath(DEFAULT_SESSION, path);

describe("organization", () => {
  it("reads the organisation out of its 201 envelope", async () => {
    const organization = {
      name: "acme",
      display_name: "Acme",
      organization_id: "org_acme",
      created_at: "2026-01-01T00:00:00Z",
    };
    mockApi(
      http.get(at("/organization"), () =>
        HttpResponse.json(
          { message: "success", organization },
          { status: 201 },
        ),
      ),
    );
    await expect(getOrganization({ org: ORG })).resolves.toEqual(organization);
  });

  it("rejects a reply with no organisation", async () => {
    mockApi(http.get(at("/organization"), () => HttpResponse.json({})));
    await expect(getOrganization({ org: ORG })).rejects.toThrow(TypeError);
  });

  it("reads and writes the notification interval", async () => {
    let sent: unknown;
    mockApi(
      http.get(at("/notifications/settings/"), () =>
        HttpResponse.json({ club_interval_seconds: 300 }),
      ),
      http.patch(at("/notifications/settings/"), async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ club_interval_seconds: 900 });
      }),
    );
    await expect(getNotificationSettings({ org: ORG })).resolves.toEqual({
      club_interval_seconds: 300,
    });
    await updateNotificationSettings(
      { club_interval_seconds: 900 },
      { org: ORG },
    );
    expect(sent).toEqual({ club_interval_seconds: 900 });
  });
});

describe("members", () => {
  it("lists the members", async () => {
    const members = [
      {
        id: "1",
        email: "a@x.io",
        role: "admin",
        is_admin: true,
        is_service_account: false,
      },
    ];
    mockApi(
      http.get(at("/users/"), () =>
        HttpResponse.json({ message: "success", members }),
      ),
    );
    await expect(listMembers({ org: ORG })).resolves.toEqual(members);
  });

  it("rejects a reply with no members", async () => {
    mockApi(http.get(at("/users/"), () => HttpResponse.json({})));
    await expect(listMembers({ org: ORG })).rejects.toThrow(TypeError);
  });
});

describe("defaults", () => {
  it("reads a user with none as four empty slots", async () => {
    mockApi(
      http.get(at("/adapter/default_triad/"), () => HttpResponse.json({})),
    );
    await expect(getDefaultProfiles({ org: ORG })).resolves.toEqual({
      llm: null,
      embedding: null,
      vector_db: null,
      x2text: null,
    });
  });

  it("reads each slot from its column", async () => {
    mockApi(
      http.get(at("/adapter/default_triad/"), () =>
        HttpResponse.json({
          id: "row",
          default_llm_adapter: "a",
          default_embedding_adapter: "b",
          default_vector_db_adapter: null,
          default_x2text_adapter: "d",
        }),
      ),
    );
    await expect(getDefaultProfiles({ org: ORG })).resolves.toEqual({
      llm: "a",
      embedding: "b",
      vector_db: null,
      x2text: "d",
    });
  });

  it.each([
    ["llm", "llm_default"],
    ["embedding", "embedding_default"],
    ["vector_db", "vector_db_default"],
    ["x2text", "x2text_default"],
  ] as const)("sets only the %s slot, as %s", async (slot, key) => {
    let sent: unknown;
    mockApi(
      http.post(at("/adapter/default_triad/"), async ({ request }) => {
        sent = await request.json();
        return new HttpResponse(null, { status: 200 });
      }),
    );
    await setDefaultProfile(slot, "p-1", { org: ORG });
    expect(sent).toEqual({ [key]: "p-1" });
  });

  it("lists a type's profiles with their use, and its providers", async () => {
    const urls: URL[] = [];
    mockApi(
      http.get(at("/adapter/"), ({ request }) => {
        urls.push(new URL(request.url));
        return HttpResponse.json([]);
      }),
      http.get(at("/supported_adapters/"), ({ request }) => {
        urls.push(new URL(request.url));
        return HttpResponse.json([]);
      }),
    );
    await listDefaultCandidates("EMBEDDING", { org: ORG });
    await listAdapterProviders("LLM", { org: ORG });
    expect(urls[0].searchParams.get("adapter_type")).toBe("EMBEDDING");
    expect(urls[0].searchParams.get("with_usage")).toBe("true");
    expect(urls[1].searchParams.get("adapter_type")).toBe("LLM");
  });
});
