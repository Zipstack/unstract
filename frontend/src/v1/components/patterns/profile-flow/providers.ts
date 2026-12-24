import { providerKey } from "@v1/lib/provider";
import type { AdapterType } from "@v1/services/adapters";
import type { ProfileTarget, Provider } from "./types";

/*
 * Display names for providers whose catalogue name is a code name
 * ("AzureOpenAIEmbedding", "S3/Minio"). Keyed by provider key, so an LLM and
 * an embedding adapter of one vendor read the same. A key missing here is
 * shown by `normaliseProviderName`'s fallback.
 */
const DISPLAY_NAMES: Readonly<Record<string, string>> = {
  azureopenai: "Azure OpenAI",
  azure_ai_foundry: "Azure AI Foundry",
  bedrock: "AWS Bedrock",
  vertexai: "Vertex AI",
  nvidiabuild: "NVIDIA Build",
  openaicompatible: "OpenAI Compatible",
  googledocumentai: "Google Document AI",
  llmwhisperer: "LLMWhisperer",
  unstructuredcommunity: "Unstructured IO Community",
  unstructuredenterprise: "Unstructured IO Enterprise",
  postgres: "PostgreSQL",
  postgresql: "PostgreSQL",
  minio: "S3 / MinIO",
  gdrive: "Google Drive",
  box: "Box",
  sftp: "SFTP / SSH",
  mssql: "Microsoft SQL Server",
  localstorage: "Local Storage",
  http: "HTTP(S) File Server",
};

/** A provider's name for display: the curated name, else the catalogue's, tidied. */
export function normaliseProviderName(id: string, name: string): string {
  const key = providerKey(id);
  if (Object.hasOwn(DISPLAY_NAMES, key)) {
    return DISPLAY_NAMES[key];
  }
  const tidy = name
    .replace(/\s+(connector|embedding)$/i, "")
    .replace(/(?<=\S)(Embedding)$/, "")
    .replace(/\s+/g, " ")
    .trim();
  return tidy || name;
}

/** No Op adapters exist for internal testing and are never offered (D12). */
export function isNoOpProvider(id: string, name: string): boolean {
  return /^noop/i.test(providerKey(id)) || /^no\s*op\b/i.test(name.trim());
}

/** The Popular group's provider keys, in order, per target. */
const POPULAR_ADAPTERS: Readonly<Record<AdapterType, readonly string[]>> = {
  LLM: ["openai", "azureopenai", "anthropic", "bedrock", "vertexai", "gemini"],
  EMBEDDING: ["openai", "azureopenai", "bedrock", "vertexai"],
  VECTOR_DB: ["postgres", "qdrant", "pinecone", "milvus"],
  X2TEXT: ["llmwhisperer", "llamaparse"],
  OCR: [],
};

const POPULAR_CONNECTORS: readonly string[] = [
  "gdrive",
  "minio",
  "sharepoint",
  "google_cloud_storage",
  "azure_cloud_storage",
  "postgresql",
];

export function popularKeys(target: ProfileTarget): readonly string[] {
  return target.kind === "adapter"
    ? POPULAR_ADAPTERS[target.adapterType]
    : POPULAR_CONNECTORS;
}

export type ProviderGroups = Readonly<{
  popular: readonly Provider[];
  all: readonly Provider[];
}>;

/**
 * The grid's groups for `query`. Popular lists the popular providers on
 * offer, in their curated order; All lists everything A–Z. A search shows
 * only All, so a match is listed once.
 */
export function groupProviders(
  providers: readonly Provider[],
  target: ProfileTarget,
  query: string,
): ProviderGroups {
  const needle = query.trim().toLowerCase();
  const all = [...providers]
    .filter(
      (p) =>
        needle === "" ||
        p.name.toLowerCase().includes(needle) ||
        providerKey(p.id).toLowerCase().includes(needle),
    )
    .sort((a, b) => a.name.localeCompare(b.name));
  if (needle !== "") {
    return { popular: [], all };
  }
  const popular = popularKeys(target)
    .map((key) => providers.find((p) => providerKey(p.id) === key))
    .filter((p): p is Provider => p !== undefined);
  return { popular, all };
}
