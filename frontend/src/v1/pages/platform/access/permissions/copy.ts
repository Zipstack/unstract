/*
 * The Permissions segment's wording. Titles and order are frame P12's, keyed
 * by capability. Each description is the backend's: it says what the setting
 * actually grants, which for three rows is not what P12's copy says (P12
 * describes model defaults, role changes and every key type). A capability
 * the design does not name keeps the backend's label and goes last.
 */
import type { CapabilityKey } from "@v1/lib/permissions";
import type {
  CapabilityDetail,
  CapabilitySetting,
} from "@v1/services/capabilities";

const TITLES: Readonly<Record<CapabilityKey, string>> = {
  create_llm_adapters: "Create LLM adapters",
  create_connectors: "Create connectors",
  create_other_adapters:
    "Create vector DB, embedding and text extractor adapters",
  manage_api_keys: "Create and rotate API keys",
  manage_members: "Invite members and change roles",
  change_platform_defaults: "Change platform defaults",
  delete_workflows_and_deployments: "Delete workflows and deployments",
};

const ORDER = Object.keys(TITLES);

export const SETTING_LABELS: Readonly<Record<CapabilitySetting, string>> = {
  admins_only: "Admins only",
  any_member: "Any member",
};

export const LEGACY_NOTE =
  "Two of these were loose toggles at the bottom of Platform Settings; the rest had no control at all.";

export type PermissionRow = CapabilityDetail & Readonly<{ title: string }>;

/** The rows to show: the design's titles and order. */
export function toRows(
  capabilities: readonly CapabilityDetail[],
): readonly PermissionRow[] {
  const rank = (key: string) => {
    const at = ORDER.indexOf(key);
    return at === -1 ? ORDER.length : at;
  };
  return [...capabilities]
    .sort((a, b) => rank(a.key) - rank(b.key))
    .map((capability) => ({
      ...capability,
      title: (TITLES[capability.key] as string | undefined) ?? capability.label,
    }));
}

const WORDS = [
  "no",
  "one",
  "two",
  "three",
  "four",
  "five",
  "six",
  "seven",
  "eight",
  "nine",
  "ten",
];

const word = (n: number) => WORDS[n] ?? String(n);
const capitalised = (text: string) =>
  text.charAt(0).toUpperCase() + text.slice(1);

/** The band's headline, e.g. "Six of seven capabilities are admin-only". */
export function headline(rows: readonly CapabilityDetail[]): string {
  const total = rows.length;
  const restricted = rows.filter((r) => r.setting === "admins_only").length;
  if (restricted === 0) {
    return "Every capability is open to any member";
  }
  if (restricted === total) {
    return `All ${word(total)} capabilities are admin-only`;
  }
  const verb = restricted === 1 ? "is" : "are";
  return `${capitalised(word(restricted))} of ${word(total)} capabilities ${verb} admin-only`;
}

/** The toast after a save, e.g. "Create connectors is now open to any member". */
export function savedMessage(
  title: string,
  setting: CapabilitySetting,
): string {
  return setting === "admins_only"
    ? `${title} is now admin-only`
    : `${title} is now open to any member`;
}
