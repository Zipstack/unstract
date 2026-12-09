#!/usr/bin/env node
/*
 * Writes src/v1/test/fixtures/schemas.fixture.json: every JSON schema the
 * adapter, connector, tool-settings and workflow endpoint schema endpoints
 * return, as they return it, for the schema-form contract test (P1-T20).
 *
 *   adapter_schema/?id=        the SDK adapter's static JSON schema
 *   connector_schema/?id=      the connector's static json_schema.json
 *   tool_settings_schema/<id>/ Spec.from_dict(registry spec).to_dict(), with
 *                              every `adapterType` property given its enum of
 *                              the org's adapters (ToolProcessor), and the
 *                              Prompt Studio export's spec (frame_spec)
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

/** The tool-settings endpoint's output for a registry spec (dto.Spec round trip plus adapter enums). */
function toolSettings(spec) {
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

const FRAME_SPEC_SOURCE =
  "backend/prompt_studio/prompt_studio_registry_v2/prompt_studio_registry_helper.py";
// frame_spec builds its spec in Python, so PROMPT_STUDIO_SPEC copies it by
// hand. The digest of that function's text pins the copy: when it changes,
// the build fails until both are updated together.
const FRAME_SPEC_SHA256 =
  "e77ce4ce6e6d153ef0dc591a727bfd27a49c5db6dd73e4b6a66df00093c6ddb9";

/** frame_spec's own lines: from its `def` to the next method of the class. */
function frameSpecSource() {
  const lines = fs
    .readFileSync(path.join(REPO, FRAME_SPEC_SOURCE), "utf8")
    .split("\n");
  const start = lines.findIndex((line) =>
    line.startsWith("    def frame_spec("),
  );
  if (start === -1) {
    throw new Error(
      `v1-schema-fixtures: no frame_spec in ${FRAME_SPEC_SOURCE}`,
    );
  }
  const end = lines.findIndex(
    (line, index) => index > start && /^ {4}(@|def )/.test(line),
  );
  return `${lines.slice(start, end === -1 ? undefined : end).join("\n")}\n`;
}

function checkFrameSpec() {
  const digest = createHash("sha256").update(frameSpecSource()).digest("hex");
  if (digest !== FRAME_SPEC_SHA256) {
    console.error(
      `v1-schema-fixtures: frame_spec in ${FRAME_SPEC_SOURCE} changed ` +
        `(sha256 ${digest}). Update PROMPT_STUDIO_SPEC to match it, then ` +
        "FRAME_SPEC_SHA256.",
    );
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
    if (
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
      schema: toolSettings(tool.spec),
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

checkFrameSpec();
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
