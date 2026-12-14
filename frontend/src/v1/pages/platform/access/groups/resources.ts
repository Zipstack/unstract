import type { GroupResource } from "@v1/services/groups";

/* What a group reaches, summed up by kind (frames P09, P10). */

const KINDS: Readonly<Record<string, readonly [string, string]>> = {
  workflow: ["workflow", "workflows"],
  pipeline: ["pipeline", "pipelines"],
  api_deployment: ["API deployment", "API deployments"],
  connector_instance: ["connector", "connectors"],
  adapter_instance: ["adapter", "adapters"],
  custom_tool: ["Prompt Studio project", "Prompt Studio projects"],
  agentic_project: ["Agentic Studio project", "Agentic Studio projects"],
  lookup: ["look-up", "look-ups"],
};

const kindWords = (kind: string, count: number): string => {
  const [one, many] = KINDS[kind] ?? [
    kind.replaceAll("_", " "),
    `${kind.replaceAll("_", " ")}s`,
  ];
  return `${count} ${count === 1 ? one : many}`;
};

export type ResourceGroup = Readonly<{
  kind: string;
  /** "9 workflows". */
  label: string;
  names: readonly string[];
}>;

/** One entry per kind, in the order the kinds first appear. */
export function groupResources(
  resources: readonly GroupResource[],
): readonly ResourceGroup[] {
  const byKind = new Map<string, string[]>();
  for (const r of resources) {
    const names = byKind.get(r.kind) ?? [];
    names.push(r.name);
    byKind.set(r.kind, names);
  }
  return [...byKind].map(([kind, names]) => ({
    kind,
    label: kindWords(kind, names.length),
    names,
  }));
}

/** "3 workflows · 2 API deployments", or "Nothing yet". */
export function grantsSummary(resources: readonly GroupResource[]): string {
  const groups = groupResources(resources);
  return groups.length === 0
    ? "Nothing yet"
    : groups.map((g) => g.label).join(" · ");
}

/** "Invoice split · Claims intake · KYC batch · 6 more". */
export function namesPreview(names: readonly string[], shown = 3): string {
  const head = names.slice(0, shown).join(" · ");
  return names.length > shown ? `${head} · ${names.length - shown} more` : head;
}
