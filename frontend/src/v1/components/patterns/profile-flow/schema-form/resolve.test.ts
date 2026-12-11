import { describe, expect, it } from "vitest";
import {
  fieldKeys,
  type JsonSchema,
  matches,
  resolveSchema,
  submittable,
  VARIANT_PREFIX,
  validate,
  withDefaults,
} from "./resolve";

// Shaped like sdk1's openai.json: a reasoning effort only when reasoning is on.
const OPENAI: JsonSchema = {
  title: "OpenAI LLM",
  type: "object",
  required: ["adapter_name", "api_key"],
  properties: {
    adapter_name: { type: "string", title: "Name", default: "" },
    api_key: { type: "string", title: "API Key", format: "password" },
    max_tokens: {
      type: "number",
      title: "Maximum Output Tokens",
      minimum: 0,
      multipleOf: 1,
      default: 4096,
    },
    enable_reasoning: {
      type: "boolean",
      title: "Enable Reasoning",
      default: false,
    },
  },
  allOf: [
    {
      if: { properties: { enable_reasoning: { const: true } } },
      // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
      then: {
        properties: {
          reasoning_effort: {
            type: "string",
            title: "Reasoning Effort",
            enum: ["low", "medium", "high"],
            default: "medium",
          },
        },
        required: ["reasoning_effort"],
      },
    },
  ],
};

// Shaped like the PostgreSQL connector: a URL, or the parameters.
const POSTGRES: JsonSchema = {
  type: "object",
  allOf: [
    {
      required: ["connectorName"],
      properties: {
        connectorName: { type: "string", title: "Name of the connector" },
      },
    },
    {
      oneOf: [
        {
          title: "Postgres URL",
          properties: { connection_url: { type: "string", title: "URL" } },
          required: ["connection_url"],
        },
        {
          title: "Postgres Params",
          properties: {
            host: { type: "string", title: "Host" },
            password: { type: "string", title: "Password", format: "password" },
          },
          required: ["host", "password"],
        },
      ],
    },
  ],
};

// Shaped like SharePoint: client credentials fields depend on auth_type.
const SHAREPOINT: JsonSchema = {
  type: "object",
  required: ["connectorName"],
  properties: {
    connectorName: { type: "string", title: "Name" },
    auth_type: {
      type: "string",
      title: "Authentication Type",
      enum: ["oauth", "client_credentials"],
      enumNames: ["OAuth (Recommended)", "Client Credentials"],
      default: "oauth",
    },
  },
  dependencies: {
    auth_type: {
      oneOf: [
        { properties: { auth_type: { enum: ["oauth"] } } },
        {
          properties: {
            auth_type: { enum: ["client_credentials"] },
            client_secret: {
              type: "string",
              title: "Client Secret",
              format: "password",
            },
          },
          required: ["client_secret"],
        },
      ],
    },
  },
};

const names = (schema: JsonSchema, values: Record<string, unknown>) =>
  resolveSchema(schema, values).fields.map((f) => f.name);

describe("resolveSchema", () => {
  it("maps types to field kinds, with password fields as secrets", () => {
    const fields = resolveSchema(OPENAI, {}).fields;
    expect(fields.map((f) => [f.name, f.kind])).toEqual([
      ["adapter_name", "text"],
      ["api_key", "secret"],
      ["max_tokens", "number"],
      ["enable_reasoning", "boolean"],
    ]);
    expect(fields.find((f) => f.name === "max_tokens")?.integer).toBe(true);
    expect(fields.find((f) => f.name === "api_key")?.required).toBe(true);
  });

  it("shows an if/then branch only while its condition holds", () => {
    expect(names(OPENAI, { enable_reasoning: false })).not.toContain(
      "reasoning_effort",
    );
    const on = resolveSchema(OPENAI, { enable_reasoning: true }).fields;
    const effort = on.find((f) => f.name === "reasoning_effort");
    expect(effort).toMatchObject({ kind: "choice", required: true });
    expect(effort?.options.map((o) => o.value)).toEqual([
      "low",
      "medium",
      "high",
    ]);
  });

  it("follows an else branch when the condition fails", () => {
    const schema: JsonSchema = {
      properties: { mode: { type: "string" } },
      if: { properties: { mode: { const: "a" } } },
      // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
      then: { properties: { a: { type: "string" } } },
      else: { properties: { b: { type: "string" } } },
    };
    expect(names(schema, { mode: "a" })).toEqual(["mode", "a"]);
    expect(names(schema, { mode: "z" })).toEqual(["mode", "b"]);
  });

  it("offers a oneOf as variants and shows the chosen one's fields", () => {
    const first = resolveSchema(POSTGRES, {});
    expect(first.variants).toHaveLength(1);
    expect(first.variants[0].options).toEqual([
      "Postgres URL",
      "Postgres Params",
    ]);
    expect(first.variants[0].selected).toBe(0);
    expect(first.fields.map((f) => f.name)).toEqual([
      "connectorName",
      "connection_url",
    ]);

    const key = first.variants[0].key;
    expect(key.startsWith(VARIANT_PREFIX)).toBe(true);
    const second = resolveSchema(POSTGRES, { [key]: 1 });
    expect(second.fields.map((f) => f.name)).toEqual([
      "connectorName",
      "host",
      "password",
    ]);
    expect(second.variants[0].fieldNames).toEqual(["host", "password"]);
  });

  it("picks the variant whose required fields a saved profile fills", () => {
    const resolved = resolveSchema(POSTGRES, { host: "db", password: "x" });
    expect(resolved.variants[0].selected).toBe(1);
  });

  it("keeps an inferred variant when one of its fields is cleared", () => {
    const saved = withDefaults(POSTGRES, { host: "db", password: "x" });
    const cleared = withDefaults(POSTGRES, { ...saved, password: "" });
    expect(names(POSTGRES, cleared)).toEqual([
      "connectorName",
      "host",
      "password",
    ]);
  });

  it("adds a dependency branch for the chosen enum value, defaults included", () => {
    expect(names(SHAREPOINT, {})).toEqual(["connectorName", "auth_type"]);
    const fields = resolveSchema(SHAREPOINT, {
      auth_type: "client_credentials",
    }).fields;
    expect(fields.map((f) => f.name)).toEqual([
      "connectorName",
      "auth_type",
      "client_secret",
    ]);
    expect(fields[1].options.map((o) => o.label)).toEqual([
      "OAuth (Recommended)",
      "Client Credentials",
    ]);
    expect(fields[2]).toMatchObject({ kind: "secret", required: true });
  });

  it("ignores a non-object schema", () => {
    expect(resolveSchema(null as unknown as JsonSchema, {}).fields).toEqual([]);
  });
});

describe("matches", () => {
  it("checks const, enum and required", () => {
    expect(matches({ properties: { a: { const: 1 } } }, { a: 1 })).toBe(true);
    expect(matches({ properties: { a: { const: 1 } } }, { a: 2 })).toBe(false);
    expect(matches({ properties: { a: { enum: ["x"] } } }, { a: "y" })).toBe(
      false,
    );
    expect(matches({ required: ["a"] }, { a: "" })).toBe(false);
    expect(matches({ required: ["a"] }, { a: "v" })).toBe(true);
  });
});

describe("withDefaults", () => {
  it("fills defaults, including those a default reveals, and keeps given values", () => {
    const values = withDefaults(OPENAI, {
      enable_reasoning: true,
      max_tokens: 10,
    });
    expect(values).toMatchObject({
      adapter_name: "",
      max_tokens: 10,
      reasoning_effort: "medium",
    });
  });
});

describe("validate", () => {
  const form = resolveSchema(OPENAI, {});
  it("requires required fields", () => {
    expect(validate(form, { adapter_name: "n" })).toEqual({
      api_key: "API Key is required.",
    });
  });
  it("checks numbers", () => {
    const base = { adapter_name: "n", api_key: "k" };
    expect(validate(form, { ...base, max_tokens: -1 }).max_tokens).toBe(
      "Maximum Output Tokens must be at least 0.",
    );
    expect(validate(form, { ...base, max_tokens: 1.5 }).max_tokens).toBe(
      "Maximum Output Tokens must be a whole number.",
    );
    expect(validate(form, { ...base, max_tokens: "x" }).max_tokens).toBe(
      "Maximum Output Tokens must be a number.",
    );
    const capped = resolveSchema(
      { properties: { n: { type: "number", title: "N", maximum: 5 } } },
      {},
    );
    expect(validate(capped, { n: 6 }).n).toBe("N must be at most 5.");
    expect(validate(form, { ...base, max_tokens: 8 })).toEqual({});
  });
});

describe("submittable", () => {
  it("sends shown fields only, with no variant keys or blanks, numbers as numbers", () => {
    const key = resolveSchema(POSTGRES, {}).variants[0].key;
    const values = {
      [key]: 1,
      connectorName: "pg",
      connection_url: "postgres://hidden",
      host: "db",
      password: "",
    };
    expect(submittable(resolveSchema(POSTGRES, values), values)).toEqual({
      connectorName: "pg",
      host: "db",
    });
    expect(
      submittable(resolveSchema(OPENAI, {}), { max_tokens: "12" }),
    ).toEqual({ max_tokens: 12 });
  });
});

const VERTEX: JsonSchema = {
  type: "object",
  properties: {
    adapter_name: { type: "string", title: "Name" },
    safety_settings: {
      type: "object",
      title: "Safety settings",
      properties: {
        hate_speech: {
          type: "string",
          enum: ["BLOCK_NONE", "BLOCK_ONLY_HIGH"],
          default: "BLOCK_ONLY_HIGH",
        },
        harassment: {
          type: "string",
          enum: ["BLOCK_NONE", "BLOCK_ONLY_HIGH"],
          default: "BLOCK_ONLY_HIGH",
        },
      },
    },
  },
};

describe("fieldKeys", () => {
  it("lists every field the form can show, in any branch", () => {
    expect([...fieldKeys(SHAREPOINT)].sort()).toEqual([
      "auth_type",
      "client_secret",
      "connectorName",
    ]);
    expect(fieldKeys(POSTGRES).has("password")).toBe(true);
    expect(fieldKeys(OPENAI).has("reasoning_effort")).toBe(true);
  });

  it("leaves out object settings, which pass through instead", () => {
    expect([...fieldKeys(VERTEX)]).toEqual(["adapter_name"]);
  });
});

describe("object settings", () => {
  it("default from their properties when absent, and are kept when set", () => {
    expect(withDefaults(VERTEX, {}).safety_settings).toEqual({
      hate_speech: "BLOCK_ONLY_HIGH",
      harassment: "BLOCK_ONLY_HIGH",
    });
    const stored = { hate_speech: "BLOCK_NONE" };
    expect(
      withDefaults(VERTEX, { safety_settings: stored }).safety_settings,
    ).toBe(stored);
  });
});

describe("matches with combinators", () => {
  const LOW_COST = { properties: { mode: { const: "low_cost" } } };
  it("evaluates anyOf, allOf and oneOf inside a condition", () => {
    expect(matches({ anyOf: [LOW_COST] }, { mode: "form" })).toBe(false);
    expect(matches({ anyOf: [LOW_COST] }, { mode: "low_cost" })).toBe(true);
    expect(
      matches({ allOf: [LOW_COST, { required: ["x"] }] }, { mode: "low_cost" }),
    ).toBe(false);
    expect(matches({ oneOf: [LOW_COST, LOW_COST] }, { mode: "low_cost" })).toBe(
      false,
    );
  });

  it("hides an if/then branch whose anyOf condition fails", () => {
    const schema: JsonSchema = {
      properties: { mode: { type: "string", enum: ["form", "low_cost"] } },
      allOf: [
        {
          if: { anyOf: [LOW_COST] },
          // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
          then: {
            properties: { median_filter_size: { type: "integer" } },
            required: ["median_filter_size"],
          },
        },
      ],
    };
    const names = (mode: string) =>
      resolveSchema(schema, { mode }).fields.map((f) => f.name);
    expect(names("form")).toEqual(["mode"]);
    expect(names("low_cost")).toEqual(["mode", "median_filter_size"]);
  });
});
