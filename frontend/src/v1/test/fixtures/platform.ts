/* Fixtures for the Platform page's services, typed against their contracts. */

import type { Capability } from "@v1/lib/permissions";
import type { AdapterProvider, DefaultCandidate } from "@v1/services/defaults";
import type { Member } from "@v1/services/members";
import type { OrganizationInfo } from "@v1/services/organization";
import { apiPath, HttpResponse, http, type TestSession } from "@v1/test";

export const organizationFixture: OrganizationInfo = {
  name: "example-org",
  display_name: "Example Org",
  organization_id: "org_example",
  created_at: "2026-01-01T00:00:00Z",
};

export const memberFixtures: Member[] = [
  {
    id: "1",
    email: "ada@example.com",
    role: "admin",
    is_admin: true,
    is_service_account: false,
  },
  {
    id: "2",
    email: "grace@example.com",
    role: "admin",
    is_admin: true,
    is_service_account: false,
  },
  {
    id: "3",
    email: "linus@example.com",
    role: "admin",
    is_admin: true,
    is_service_account: false,
  },
  {
    id: "4",
    email: "bot@example.com",
    role: "admin",
    is_admin: true,
    is_service_account: true,
  },
  {
    id: "5",
    email: "ken@example.com",
    role: "user",
    is_admin: false,
    is_service_account: false,
  },
];

const candidate = (
  id: string,
  adapter_id: string,
  adapter_name: string,
  adapter_type: DefaultCandidate["adapter_type"],
  extra: Partial<DefaultCandidate> = {},
): DefaultCandidate => ({
  id,
  adapter_id,
  adapter_name,
  adapter_type,
  description: null,
  icon: "",
  created_at: "2026-11-01T10:00:00Z",
  modified_at: "2026-11-01T10:00:00Z",
  used_in_count: 0,
  ...extra,
});

export const candidateFixtures = {
  LLM: [
    candidate("llm-1", "azureopenai|1", "azure-gpt-4o", "LLM", {
      model: "gpt-4o",
      used_in_count: 23,
    }),
    candidate("llm-2", "anthropic|1", "claude", "LLM", {
      model: "claude-sonnet",
      used_in_count: 1,
    }),
    candidate("llm-3", "palm|1", "old-palm", "LLM", { is_deprecated: true }),
  ],
  EMBEDDING: [
    candidate("emb-1", "azureopenai|2", "azure-openai-ada-2", "EMBEDDING", {
      model: "ada-002",
      used_in_count: 7,
    }),
  ],
  VECTOR_DB: [candidate("vdb-1", "qdrant|1", "qdrant-cloud", "VECTOR_DB")],
  X2TEXT: [
    candidate("x2t-1", "llmwhisperer|1", "llm-whisperer-v2", "X2TEXT", {
      used_in_count: 31,
    }),
  ],
} satisfies Record<string, DefaultCandidate[]>;

export const providerFixtures: AdapterProvider[] = [
  {
    id: "azureopenai|1",
    name: "Azure OpenAI",
    description: "",
    icon: "",
    adapter_type: "LLM",
  },
];

export type PlatformFixture = Readonly<{
  notificationSeconds?: number;
  /** What GET answers on the second read: someone else saved since. */
  notificationSecondsLater?: number;
  defaults?: Record<string, string | null> | Record<string, never>;
  candidates?: Partial<
    Record<keyof typeof candidateFixtures, DefaultCandidate[]>
  >;
  capabilities?: Capability[];
  region?: string;
  members?: Member[];
  /** Overrides the organisation's fields. */
  organization?: Partial<OrganizationInfo>;
  /** Records each request as `METHOD path?query body`. */
  seen?: string[];
}>;

/** Answers every read the Platform page makes, and its two writes. */
export function platformHandlers(
  session: TestSession,
  options: PlatformFixture = {},
) {
  const seen = options.seen;
  const log = async (request: Request) => {
    const url = new URL(request.url);
    const body =
      request.method === "GET" ? "" : ` ${await request.clone().text()}`;
    seen?.push(`${request.method} ${url.pathname}${url.search}${body}`);
  };
  let notificationReads = 0;
  // The triad answers what was last set, as the backend does.
  let triad: Record<string, string | null> = { ...options.defaults };
  return [
    http.get(apiPath(session, "/organization"), async ({ request }) => {
      await log(request);
      return HttpResponse.json(
        {
          message: "success",
          organization: { ...organizationFixture, ...options.organization },
        },
        { status: 201 },
      );
    }),
    http.get("/api/v1/organization", () =>
      HttpResponse.json({
        organizations: [
          // Another organisation first: the page must pick its own row.
          {
            id: "org-other",
            name: "other",
            display_name: "Other",
            region: "eu-west",
          },
          {
            id: session.organization.id,
            name: session.organization.urlName,
            display_name: session.organization.name,
            region: options.region,
          },
        ],
      }),
    ),
    http.get(
      apiPath(session, "/notifications/settings/"),
      async ({ request }) => {
        await log(request);
        notificationReads += 1;
        const later = options.notificationSecondsLater;
        const seconds =
          notificationReads > 1 && later !== undefined
            ? later
            : (options.notificationSeconds ?? 300);
        return HttpResponse.json({ club_interval_seconds: seconds });
      },
    ),
    http.patch(
      apiPath(session, "/notifications/settings/"),
      async ({ request }) => {
        await log(request);
        return HttpResponse.json(await request.json());
      },
    ),
    http.get(apiPath(session, "/users/"), () =>
      HttpResponse.json({
        message: "success",
        members: options.members ?? memberFixtures,
      }),
    ),
    http.get(apiPath(session, "/organization/capabilities/"), () =>
      HttpResponse.json({ capabilities: options.capabilities ?? [] }),
    ),
    http.get(
      apiPath(session, "/adapter/default_triad/"),
      async ({ request }) => {
        await log(request);
        return HttpResponse.json(triad);
      },
    ),
    http.post(
      apiPath(session, "/adapter/default_triad/"),
      async ({ request }) => {
        await log(request);
        const body = (await request.json()) as Record<string, string>;
        for (const [key, id] of Object.entries(body)) {
          triad = {
            ...triad,
            [`default_${key.replace(/_default$/, "")}_adapter`]: id,
          };
        }
        return new HttpResponse(null, { status: 200 });
      },
    ),
    http.get(apiPath(session, "/adapter/"), async ({ request }) => {
      await log(request);
      const type = new URL(request.url).searchParams.get(
        "adapter_type",
      ) as keyof typeof candidateFixtures;
      return HttpResponse.json(
        options.candidates?.[type] ?? candidateFixtures[type] ?? [],
      );
    }),
    http.get(apiPath(session, "/supported_adapters/"), ({ request }) => {
      const type = new URL(request.url).searchParams.get("adapter_type");
      return HttpResponse.json(
        providerFixtures.filter((p) => p.adapter_type === type),
      );
    }),
  ];
}
