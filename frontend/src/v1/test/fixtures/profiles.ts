/* Fixtures for the profile flows (services/adapters, services/connectors), typed against their contracts. */

import type {
  Adapter,
  AdapterDetail,
  AdapterProvider,
  AdapterSchema,
} from "@v1/services/adapters";
import type {
  Connector,
  ConnectorDetail,
  ConnectorProvider,
  ConnectorSchema,
} from "@v1/services/connectors";

export const OPENAI_ID = "openai|502ecf49-e47c-445c-9907-6d4b90c5cd17";
export const ANTHROPIC_ID = "anthropic|90ebd4cd-2f19-4cef-a884-9eeb6ac0f203";
export const GDRIVE_ID = "gdrive|3ac4b966-9136-4261-944a-bdbfc51cd21c";
export const MINIO_ID = "minio|c799f6e3-2b57-434e-aaac-b5daa415da19";

export const llmProviders: AdapterProvider[] = [
  {
    id: OPENAI_ID,
    name: "OpenAI",
    description: "OpenAI LLM",
    icon: "/icons/adapter-icons/OpenAI.png",
    adapter_type: "LLM",
  },
  {
    id: ANTHROPIC_ID,
    name: "Anthropic",
    description: "Anthropic LLM",
    icon: "/icons/adapter-icons/Anthropic.png",
    adapter_type: "LLM",
  },
  {
    id: "noOpLlm|00000000-0000-0000-0000-000000000000",
    name: "No Op LLM",
    description: "",
    icon: "",
    adapter_type: "LLM",
  },
];

export const openaiSchema: AdapterSchema = {
  json_schema: {
    title: "OpenAI LLM",
    type: "object",
    required: ["adapter_name", "api_key"],
    properties: {
      adapter_name: { type: "string", title: "Name", default: "" },
      api_key: { type: "string", title: "API Key", format: "password" },
      model: { type: "string", title: "Model", default: "gpt-4o" },
    },
  },
};

export const llmRows: Adapter[] = [
  {
    id: "a1",
    adapter_id: OPENAI_ID,
    adapter_name: "gpt prod",
    adapter_type: "LLM",
    description: null,
    icon: "",
    created_at: "2026-11-01T10:00:00Z",
    modified_at: "2026-11-02T10:00:00Z",
    is_owner: true,
    created_by_email: "owner@example.com",
    last_test_status: "connected",
    last_tested_at: "2026-11-02T10:00:00Z",
  },
  {
    id: "a2",
    adapter_id: ANTHROPIC_ID,
    adapter_name: "claude shared",
    adapter_type: "LLM",
    description: null,
    icon: "",
    created_at: "2026-11-01T10:00:00Z",
    modified_at: "2026-11-03T10:00:00Z",
    is_owner: false,
    created_by_email: "someone@example.com",
    last_test_status: "never_tested",
    last_tested_at: null,
  },
];

export const openaiDetail: AdapterDetail = {
  ...llmRows[0],
  adapter_metadata: {
    adapter_name: "gpt prod",
    api_key: "sk-secret",
    model: "gpt-4o",
  },
};

export const connectorProviders: ConnectorProvider[] = [
  {
    id: GDRIVE_ID,
    name: "Google Drive",
    description: "",
    icon: "",
    can_read: true,
    can_write: true,
    connector_mode: "FILESYSTEM",
  },
  {
    id: MINIO_ID,
    name: "S3/Minio",
    description: "",
    icon: "",
    can_read: true,
    can_write: true,
    connector_mode: "FILESYSTEM",
  },
  {
    id: "manual|1",
    name: "Manual review",
    description: "",
    icon: "",
    can_read: false,
    can_write: true,
    connector_mode: "MANUAL_REVIEW",
  },
];

export const gdriveSchema: ConnectorSchema = {
  oauth: true,
  python_social_auth_backend: "google-oauth2",
  json_schema: {
    type: "object",
    required: ["connectorName"],
    properties: {
      connectorName: {
        type: "string",
        title: "Name of the connector",
        default: "Google Drive",
      },
    },
  },
};

export const minioSchema: ConnectorSchema = {
  oauth: false,
  python_social_auth_backend: "",
  json_schema: {
    type: "object",
    required: ["connectorName", "key"],
    properties: {
      connectorName: { type: "string", title: "Name", default: "S3" },
      key: { type: "string", title: "Access key" },
      secret: { type: "string", title: "Secret", format: "password" },
    },
  },
};

export const connectorRows: Connector[] = [
  {
    id: "c1",
    connector_id: GDRIVE_ID,
    connector_name: "drive in",
    connector_mode: "FILESYSTEM",
    icon: "",
    created_at: "2026-11-01T10:00:00Z",
    modified_at: "2026-11-02T10:00:00Z",
    is_owner: true,
    created_by_email: "owner@example.com",
    last_test_status: "failed",
    last_tested_at: null,
  },
];

export const gdriveDetail: ConnectorDetail = {
  ...connectorRows[0],
  connector_metadata: { access_token: "tok", refresh_token: "ref" },
};
