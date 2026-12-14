/* Fixtures for services/capabilities, typed against its contract. */

import type { CapabilityKey } from "@v1/lib/permissions";
import type {
  CapabilityDetail,
  CapabilitySetting,
} from "@v1/services/capabilities";
import { apiPath, HttpResponse, http, type TestSession } from "@v1/test";

const row = (
  key: CapabilityKey,
  label: string,
  description: string,
  setting: CapabilitySetting,
): CapabilityDetail => ({
  key,
  label,
  description,
  setting,
  allowed_for_me: true,
  configurable: true,
});

/**
 * The backend's seven (tenant_account_v2/capabilities.py), in its order and
 * wording; six admin-only, as in frame P12.
 */
export const capabilityFixtures: readonly CapabilityDetail[] = [
  row(
    "create_llm_adapters",
    "Create LLM adapters",
    "Add new LLM provider connections.",
    "admins_only",
  ),
  row(
    "create_connectors",
    "Create connectors",
    "Add new source and destination connectors.",
    "admins_only",
  ),
  row(
    "create_other_adapters",
    "Create other adapters",
    "Add embedding, vector database, text extractor and OCR adapters.",
    "any_member",
  ),
  row(
    "manage_api_keys",
    "Manage API keys",
    "Create global deployment keys for deployments they own, and view or rotate the keys they created. Platform API keys stay admin-only.",
    "admins_only",
  ),
  row(
    "manage_members",
    "Manage members",
    "Invite members with the user role.",
    "admins_only",
  ),
  row(
    "change_platform_defaults",
    "Change platform defaults",
    "Change the organisation's notification settings.",
    "admins_only",
  ),
  row(
    "delete_workflows_and_deployments",
    "Delete workflows and deployments",
    "Delete workflows, API deployments and pipelines the member owns.",
    "admins_only",
  ),
];

export type CapabilitiesFixture = Readonly<{
  rows?: readonly CapabilityDetail[];
  /** The GET answers this status with an error body. */
  listStatus?: number;
  /** The PATCH answers this status with an error body. */
  patchStatus?: number;
  /** Each request, as "METHOD path body". */
  seen?: string[];
}>;

/**
 * `organization/capabilities/` with state: a PATCH changes the rows the next
 * GET answers, and `allowed_for_me` follows the setting for a member.
 */
export function capabilityHandlers(
  session: TestSession,
  {
    rows = capabilityFixtures,
    listStatus,
    patchStatus,
    seen = [],
  }: CapabilitiesFixture = {},
) {
  const url = apiPath(session, "/organization/capabilities/");
  const admin = session.role === "admin";
  let current = rows.map((row) => ({
    ...row,
    allowed_for_me: admin || row.setting === "any_member",
  }));
  return [
    http.get(url, () => {
      seen.push(`GET ${url}`);
      return listStatus
        ? HttpResponse.json(
            { detail: "Capabilities unavailable." },
            {
              status: listStatus,
            },
          )
        : HttpResponse.json({ capabilities: current });
    }),
    http.patch(url, async ({ request }) => {
      const body = (await request.json()) as Record<string, CapabilitySetting>;
      seen.push(`PATCH ${url} ${JSON.stringify(body)}`);
      if (patchStatus) {
        return HttpResponse.json(
          { detail: "Could not save the setting." },
          { status: patchStatus },
        );
      }
      current = current.map((row) => {
        const setting = body[row.key] ?? row.setting;
        return {
          ...row,
          setting,
          allowed_for_me: admin || setting === "any_member",
        };
      });
      return HttpResponse.json({ capabilities: current });
    }),
  ];
}
