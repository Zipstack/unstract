#!/usr/bin/env node
/*
 * Writes src/v1/test/fixtures/schemas.fixture.json: every JSON schema the
 * adapter, connector, tool-settings and workflow endpoint schema endpoints
 * return, as they return it, for the schema-form contract test (P1-T20).
 *
 *   adapter_schema/?id=        the SDK adapter's static JSON schema
 *   connector_schema/?id=      the connector's static json_schema.json
 *   tool_settings_schema/<id>/ the registry spec with a picker per enabled
 *                              adapter of the tool (ToolUtils), round-tripped
 *                              through dto.Spec, every `adapterType` property
 *                              given its enum of the org's adapters
 *                              (ToolProcessor); and the Prompt Studio
 *                              export's spec (frame_spec)
 *   workflow endpoint settings backend/workflow_manager/endpoint_v2/static/
 *
 *   node scripts/v1-schema-fixtures.mjs          rewrite the fixture (then
 *                                                `biome format --write` it)
 *   node scripts/v1-schema-fixtures.mjs --check  fail if it is stale
 */
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const FRONTEND = path.join(import.meta.dirname, "..");
const REPO = path.join(FRONTEND, "..");
const OUT = path.join(FRONTEND, "src/v1/test/fixtures/schemas.fixture.json");

const read = (rel) => JSON.parse(fs.readFileSync(path.join(REPO, rel), "utf8"));

/** Every file under `dir` (relative to the repo) whose path matches `test`. */
function find(dir, test) {
  const found = [];
  const visit = (rel) => {
    for (const entry of fs.readdirSync(path.join(REPO, rel), {
      withFileTypes: true,
    })) {
      const child = path.posix.join(rel, entry.name);
      if (entry.isDirectory()) {
        if (entry.name !== "node_modules" && entry.name !== "__pycache__") {
          visit(child);
        }
      } else if (test.test(child)) {
        found.push(child);
      }
    }
  };
  visit(dir);
  // Code-unit order, the same on every machine (localeCompare is not).
  return found.sort((a, b) => Number(a > b) - Number(a < b));
}

// What ToolProcessor puts in an `adapterType` property: the org's adapters of that type.
const SAMPLE_ADAPTERS = {
  enum: [
    "5f2b8c8e-0000-4000-8000-000000000001",
    "5f2b8c8e-0000-4000-8000-000000000002",
  ],
  enumNames: ["Team GPT", "Claude for extraction"],
};

// dto.Spec's get_*_adapter_properties_keys: the AdapterTypes values.
const ADAPTER_TYPES = new Set([
  "LLM",
  "EMBEDDING",
  "VECTOR_DB",
  "X2TEXT",
  "OCR",
]);

/**
 * adapter_processor_v2/image_output_gating.py, filter_image_output_mode:
 * without the cloud VLM plugin (OSS), LLMWhisperer's `image` output mode and
 * every allOf block conditioned on it are dropped.
 */
function withoutImageMode(schema) {
  const copy = structuredClone(schema);
  const mode = copy.properties?.output_mode;
  const index = mode?.enum?.indexOf("image") ?? -1;
  if (index === -1) {
    return copy;
  }
  mode.enum.splice(index, 1);
  mode.enumNames?.splice(index, 1);
  if (copy.allOf) {
    copy.allOf = copy.allOf.filter(
      (block) => block.if?.properties?.output_mode?.const !== "image",
    );
  }
  return copy;
}

// ToolUtils.get_json_schema_for_tool's adapter lists: the tool's
// properties.adapter key, the AdapterTypes value and the default
// adapterIdKey (AdapterPropertyKey) for a model without its own adapterId.
const TOOL_ADAPTERS = [
  ["languageModels", "LLM", "llmAdapterId"],
  ["embeddingServices", "EMBEDDING", "embeddingAdapterId"],
  ["vectorStores", "VECTOR_DB", "vectorDbAdapterId"],
  ["textExtractors", "X2TEXT", "x2TextAdapterId"],
  ["ocrs", "OCR", "ocrAdapterId"],
];

/**
 * tool_utils.py, ToolUtils.get_json_schema_for_tool: each enabled adapter in
 * the tool's properties adds a `<type>-<n>` picker (get_adapter_schema),
 * required when the adapter is.
 */
function withAdapterPickers(spec, adapter = {}) {
  const properties = { ...(spec.properties ?? {}) };
  const required = [...(spec.required ?? [])];
  for (const [list, type, defaultIdKey] of TOOL_ADAPTERS) {
    const enabled = (adapter[list] ?? []).filter((model) => model.isEnabled);
    enabled.forEach((model, index) => {
      const key = `${type}-${index + 1}`;
      properties[key] = {
        adapterType: type,
        type: "string",
        title: model.title ?? null,
        description: model.description ?? null,
        enum: [],
        adapterIdKey: model.adapterId || defaultIdKey,
      };
      if (model.isRequired) {
        required.push(key);
      }
    });
  }
  return { ...spec, properties, required };
}

/** The tool-settings endpoint's output for a tool (adapter pickers, dto.Spec round trip, adapter enums). */
function toolSettings(toolSpec, adapter) {
  const spec = withAdapterPickers(toolSpec, adapter);
  const properties = Object.fromEntries(
    Object.entries(spec.properties ?? {}).map(([key, prop]) =>
      ADAPTER_TYPES.has(prop.adapterType)
        ? [key, { ...prop, ...SAMPLE_ADAPTERS }]
        : [key, prop],
    ),
  );
  return {
    title: spec.title ?? "",
    description: spec.description ?? "",
    type: spec.type ?? "",
    required: spec.required ?? [],
    properties,
  };
}

const TOOL_UTILS_SOURCE =
  "unstract/tool-registry/src/unstract/tool_registry/tool_utils.py";

const FRAME_SPEC_SOURCE =
  "backend/prompt_studio/prompt_studio_registry_v2/prompt_studio_registry_helper.py";

/*
 * The backend code this script copies by hand. The digest of each
 * definition's text pins its copy: when one changes, the build fails until
 * the copy and its digest are updated together. CI's path filter
 * (ci-frontend-v1.yaml) lists each file, so a backend-only PR runs the check.
 */
const PINS = [
  {
    file: FRAME_SPEC_SOURCE,
    def: "    def frame_spec(",
    copy: "PROMPT_STUDIO_SPEC",
    sha256: "e77ce4ce6e6d153ef0dc591a727bfd27a49c5db6dd73e4b6a66df00093c6ddb9",
  },
  {
    file: "backend/adapter_processor_v2/image_output_gating.py",
    def: "def filter_image_output_mode(",
    copy: "withoutImageMode",
    sha256: "ea430b9c59b7759f6dfa878133728fe3605901cc80473912a76e466789010c6f",
  },
  {
    file: "backend/adapter_processor_v2/image_output_gating.py",
    def: "def _is_image_mode_condition(",
    copy: "withoutImageMode (the allOf filter)",
    sha256: "7fead1d6a99ad9bdea090272dfde2af4943d8eebc5ef05b773d96a7f352295c8",
  },
  {
    file: "backend/tool_instance_v2/tool_processor.py",
    def: "    def get_json_schema_for_tool(",
    copy: "toolSettings",
    sha256: "49e1c02f6b3959bb9d8aec1a55bd5d1cda7d7d8a2fb32e0f3efa3df00d667bd0",
  },
  {
    file: "backend/tool_instance_v2/tool_processor.py",
    def: "    def update_schema_with_adapter_configurations(",
    copy: "toolSettings (SAMPLE_ADAPTERS)",
    sha256: "987ead7a8073e97ce04e0b9537641b035fd893feb16f7a584f4b4a277eb2914a",
  },
  {
    file: "backend/tool_instance_v2/tool_processor.py",
    def: "    def _update_schema_for_adapter_type(",
    copy: "toolSettings (SAMPLE_ADAPTERS)",
    sha256: "048beec759fe49c91aa1e32cc73522d90b1c6d3778bc58a0d9f3ea312f357829",
  },
  {
    file: TOOL_UTILS_SOURCE,
    def: "    def get_json_schema_for_tool(",
    copy: "TOOL_ADAPTERS, withAdapterPickers",
    sha256: "4a40cfdaa38cfaa5fe632e58c4e1b795885aca2c02663934a5f7a7177e855ac6",
  },
  {
    file: TOOL_UTILS_SOURCE,
    def: "    def process_adapter_models(",
    copy: "withAdapterPickers",
    sha256: "019d609ef5d1e1397e2d50103b7550519bbe1294bf724136b173c61442afce89",
  },
  {
    file: TOOL_UTILS_SOURCE,
    def: "    def get_adapter_schema(",
    copy: "withAdapterPickers",
    sha256: "ae43ad639dd9a87cd5b5725da1384d11b7a1e9216766a9350ab04d656a0ed545",
  },
  {
    file: TOOL_UTILS_SOURCE,
    def: "    def get_enabled_adapters(",
    copy: "withAdapterPickers (isEnabled)",
    sha256: "414152eb22a6a59295f483d70066ba80a9fcf559b2dd465f6e5b809c6424a6c7",
  },
  {
    file: "unstract/tool-registry/src/unstract/tool_registry/constants.py",
    def: "class AdapterPropertyKey",
    copy: "TOOL_ADAPTERS, withAdapterPickers",
    sha256: "f1f8fddca6bded1c64af72f35e254add87d2cbfff08a5e83f9651e3897644bda",
  },
  {
    file: "unstract/tool-registry/src/unstract/tool_registry/dto.py",
    def: "class Spec",
    copy: "toolSettings",
    sha256: "68c7e2a4889787b7610ebaae2f8c927defadb0603e9f4d99a4597570187277fe",
  },
  {
    file: "backend/connector_processor/connector_processor.py",
    def: "    def get_json_schema(",
    copy: "build (filesystems/ucs)",
    sha256: "87fd669a205b8c1755239583a41d6e4a37af59e16638caf13aab2b7e696fa82a",
  },
  {
    file: "backend/connector_processor/connector_processor.py",
    def: "    def get_all_supported_connectors(",
    copy: "build (queues/, databases/oracle_db)",
    sha256: "0943a9d9f227e68aeb61133f3e65e888cdfe88f6b1b23826add5aa2cdda9a64d",
  },
  {
    file: "unstract/connectors/src/unstract/connectors/filesystems/register.py",
    def: "def register_connectors(",
    copy: "isActive",
    sha256: "f12be408cdd24bc7ac0a3f05f1b025598bac0d860aeed111a390f43273a747d7",
  },
  {
    file: "unstract/connectors/src/unstract/connectors/databases/register.py",
    def: "def register_connectors(",
    copy: "isActive",
    sha256: "50148f9560746d17b19940eb5072d6e0a31de0f7791a46b18a9bcd929410389c",
  },
];

/** A definition's own lines: from its line to the next definition at its indent or less. */
function definitionSource({ file, def }) {
  const lines = fs.readFileSync(path.join(REPO, file), "utf8").split("\n");
  const start = lines.findIndex((line) => line.startsWith(def));
  if (start === -1) {
    throw new Error(`v1-schema-fixtures: no \`${def.trim()}\` in ${file}`);
  }
  const indent = def.length - def.trimStart().length;
  const next = new RegExp(`^ {0,${indent}}(@|def |class |async def )`);
  const end = lines.findIndex(
    (line, index) => index > start && next.test(line),
  );
  return `${lines.slice(start, end === -1 ? undefined : end).join("\n")}\n`;
}

function checkPins() {
  let stale = false;
  for (const pin of PINS) {
    const digest = createHash("sha256")
      .update(definitionSource(pin))
      .digest("hex");
    if (digest !== pin.sha256) {
      console.error(
        `v1-schema-fixtures: \`${pin.def.trim()}\` in ${pin.file} changed ` +
          `(sha256 ${digest}). Update ${pin.copy} to match it, then its ` +
          "sha256 in PINS.",
      );
      stale = true;
    }
  }
  if (stale) {
    process.exit(1);
  }
}

// FRAME_SPEC_SOURCE's frame_spec, as one exported tool's spec.
const PROMPT_STUDIO_SPEC = {
  title: "1b4a3c3e-0000-4000-8000-0000000000aa",
  description: "Extracts invoice fields",
  type: "object",
  required: ["challenge_llm"],
  properties: {
    challenge_llm: {
      type: "string",
      title: "Challenger LLM",
      adapterType: "LLM",
      description: "LLM to use for LLMChallenge",
      adapterIdKey: "challenge_llm_adapter_id",
      default: SAMPLE_ADAPTERS.enum[0],
    },
    enable_challenge: {
      type: "boolean",
      title: "Enable LLMChallenge",
      default: false,
      description: "Enables LLMChallenge",
    },
    summarize_as_source: {
      type: "boolean",
      title: "Enable SummarizedExtraction",
      default: false,
      description: "Enables SummarizedExtraction",
    },
    single_pass_extraction_mode: {
      type: "boolean",
      title: "Enable SinglePass Extraction",
      default: false,
      description: "Enables SinglePass Extraction",
    },
    enable_highlight: {
      type: "boolean",
      title: "Enable highlight",
      default: false,
      description: "Enables highlight",
    },
    enable_word_confidence: {
      type: "boolean",
      title: "Enable word confidence",
      default: false,
      description:
        "Enables word-level confidence (depends on enable_highlight)",
    },
  },
};

/** register.py's check: the connector package's metadata sets `"is_active": True`. */
function isActive(root, id) {
  const init = path.join(REPO, root, id, "__init__.py");
  return (
    fs.existsSync(init) &&
    /["']is_active["']\s*:\s*True\b/.test(fs.readFileSync(init, "utf8"))
  );
}

function build() {
  const entries = [];
  const sdk = "unstract/sdk1/src/unstract/sdk1/adapters";
  for (const file of find(
    sdk,
    /\/(llm1|embedding1)\/static\/[^/]+\.json$|\/src\/static\/json_schema\.json$/,
  )) {
    const rel = file.slice(sdk.length + 1);
    const id = rel.includes("/src/static/")
      ? rel.replace("/src/static/json_schema.json", "")
      : rel.replace("/static/", "/").replace(/\.json$/, "");
    entries.push({ endpoint: "adapter", id, source: file, schema: read(file) });
    if (id === "x2text/llm_whisperer_v2") {
      entries.push({
        endpoint: "adapter",
        id: `${id} (oss, image mode filtered)`,
        source: file,
        schema: withoutImageMode(read(file)),
      });
    }
  }
  const connectors = "unstract/connectors/src/unstract/connectors";
  for (const file of find(connectors, /\/static\/json_schema\.json$/)) {
    const id = file
      .slice(connectors.length + 1)
      .replace("/static/json_schema.json", "");
    // ConnectorProcessor: RedisQueue and OracleDB are not offered, and
    // UnstractCloudStorage's schema endpoint returns {} (no form to show).
    // register.py skips a connector whose metadata is not `is_active`, so
    // the endpoint cannot serve it (Box, HTTP, Local Storage).
    if (
      !isActive(connectors, id) ||
      id.startsWith("queues/") ||
      id === "databases/oracle_db" ||
      id === "filesystems/ucs"
    ) {
      continue;
    }
    entries.push({
      endpoint: "connector",
      id,
      source: file,
      schema: read(file),
    });
  }
  const registry =
    "unstract/tool-registry/tool_registry_config/public_tools.json";
  for (const [id, tool] of Object.entries(read(registry))) {
    entries.push({
      endpoint: "tool-settings",
      id,
      source: registry,
      schema: toolSettings(tool.spec, tool.properties?.adapter),
    });
  }
  entries.push({
    endpoint: "tool-settings",
    id: "prompt-studio-export",
    source: FRAME_SPEC_SOURCE,
    schema: toolSettings(PROMPT_STUDIO_SPEC),
  });
  const endpoint = "backend/workflow_manager/endpoint_v2/static";
  for (const file of find(endpoint, /\.json$/)) {
    entries.push({
      endpoint: "workflow-endpoint",
      id: file.slice(endpoint.length + 1).replace(/\.json$/, ""),
      source: file,
      schema: read(file),
    });
  }
  return `${JSON.stringify(entries, null, 2)}\n`;
}

checkPins();
const text = build();
if (process.argv.includes("--check")) {
  // Compared as data: Biome reformats the written file.
  const current = fs.existsSync(OUT) ? fs.readFileSync(OUT, "utf8") : "null";
  if (
    JSON.stringify(JSON.parse(current)) !== JSON.stringify(JSON.parse(text))
  ) {
    console.error(
      "v1-schema-fixtures: stale; run node scripts/v1-schema-fixtures.mjs",
    );
    process.exit(1);
  }
  console.log("v1-schema-fixtures: ok");
} else {
  fs.writeFileSync(OUT, text);
  console.log(`v1-schema-fixtures: wrote ${path.relative(FRONTEND, OUT)}`);
}
