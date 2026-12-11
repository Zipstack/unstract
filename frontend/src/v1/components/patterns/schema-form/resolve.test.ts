import { describe, expect, it } from "vitest";
import {
  fieldKeys,
  type JsonSchema,
  kindOf,
  matches,
  resolveSchema,
  submittable,
  submitValues,
  VARIANT_PREFIX,
  validate,
  withDefaults,
} from "./index";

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
    const fields = resolveSchema(OPENAI, { enable_reasoning: false }).fields;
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

  it("keeps a saved profile's variant while one of its required fields is cleared", () => {
    expect(
      resolveSchema(POSTGRES, { host: "", password: "x" }).variants[0].selected,
    ).toBe(1);
    const loaded = withDefaults(POSTGRES, { host: "db", password: "x" });
    const key = resolveSchema(POSTGRES, {}).variants[0].key;
    expect(loaded[key]).toBe(1);
    const cleared = withDefaults(POSTGRES, {
      ...loaded,
      host: "",
      password: "",
    });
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
  it("lets an absent property meet its const or enum, as JSON Schema does", () => {
    expect(matches({ properties: { a: { const: true } } }, {})).toBe(true);
    expect(matches({ properties: { a: { enum: ["x"] } } }, {})).toBe(true);
    expect(names(OPENAI, {})).toContain("reasoning_effort");
    expect(names(OPENAI, { enable_reasoning: false })).not.toContain(
      "reasoning_effort",
    );
  });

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
      max_tokens: 10,
      reasoning_effort: "medium",
    });
  });

  it("returns settled values unchanged on another pass", () => {
    const once = withDefaults(OPENAI, {});
    const twice = withDefaults(OPENAI, once);
    expect(twice).toEqual(once);
    expect(twice.max_tokens).toBe(4096);
  });

  it("drops a required field's blank default, as v0's removeBlankDefault does", () => {
    expect(withDefaults(OPENAI, {})).not.toHaveProperty("adapter_name");
    expect(
      withDefaults({ properties: { a: { type: "string", default: "" } } }, {}),
    ).toEqual({ a: "" });
  });
});

describe("validate", () => {
  const form = resolveSchema(OPENAI, { enable_reasoning: false });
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

  it("includes object settings, which the form now shows", () => {
    expect([...fieldKeys(VERTEX)]).toEqual(["adapter_name", "safety_settings"]);
  });

  it("leaves out what the form cannot show", () => {
    const free: JsonSchema = {
      properties: {
        name: { type: "string" },
        extra: { type: "object" },
        rows: { type: "array", items: { type: "object" } },
      },
    };
    expect([...fieldKeys(free)]).toEqual(["name"]);
  });
});

describe("object settings", () => {
  it("default from their properties when absent; set ones keep their values and gain missing defaults", () => {
    expect(withDefaults(VERTEX, {}).safety_settings).toEqual({
      hate_speech: "BLOCK_ONLY_HIGH",
      harassment: "BLOCK_ONLY_HIGH",
    });
    expect(
      withDefaults(VERTEX, { safety_settings: { hate_speech: "BLOCK_NONE" } })
        .safety_settings,
    ).toEqual({ hate_speech: "BLOCK_NONE", harassment: "BLOCK_ONLY_HIGH" });
  });

  it("resolve as nested fields and submit as an object", () => {
    const form = resolveSchema(VERTEX, {});
    const settings = form.fields.find((f) => f.name === "safety_settings");
    expect(settings?.kind).toBe("object");
    expect(settings?.form?.fields.map((f) => f.name)).toEqual([
      "hate_speech",
      "harassment",
    ]);
    expect(
      submittable(form, {
        adapter_name: "v",
        safety_settings: { hate_speech: "BLOCK_NONE", harassment: "" },
      }),
    ).toEqual({
      adapter_name: "v",
      safety_settings: { hate_speech: "BLOCK_NONE" },
    });
  });

  it("can be unshowable: then they pass through with their properties' defaults", () => {
    const schema: JsonSchema = {
      properties: {
        opaque: {
          type: "object",
          properties: {
            x: { type: "array", items: { type: "object" }, default: [] },
          },
        },
      },
    };
    expect(resolveSchema(schema, {}).fields[0].kind).toBe("object");
    const loose: JsonSchema = {
      properties: { blob: { type: "object", default: { a: 1 } } },
    };
    expect(withDefaults(loose, {})).toEqual({ blob: { a: 1 } });
    expect(resolveSchema(loose, {}).fields).toEqual([]);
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

describe("kindOf", () => {
  it.each([
    [{ type: "string" }, "text"],
    [{}, "text"],
    [{ type: ["string", "null"] }, "text"],
    [{ type: "string", format: "password" }, "secret"],
    [{ type: "string", format: "email" }, "email"],
    [{ type: "string", format: "uri" }, "url"],
    [{ type: "string", format: "url" }, "url"],
    [{ type: "string", format: "date" }, "date"],
    [{ type: "string", format: "alt-date" }, "date"],
    [{ type: "string", format: "time" }, "time"],
    [{ type: "string", format: "date-time" }, "date-time"],
    [{ type: "string", format: "alt-datetime" }, "date-time"],
    [{ type: "string", format: "color" }, "color"],
    [{ type: "string", format: "data-url" }, "file"],
    [{ type: "string", format: "cron" }, "schedule"],
    [{ type: "string", "ui:widget": "hidden" }, "hidden"],
    [{ type: "string", "ui:widget": "schedule" }, "schedule"],
    [{ type: "integer", "ui:widget": "updown" }, "number"],
    [{ type: "number" }, "number"],
    [{ type: "integer" }, "number"],
    [{ type: "boolean" }, "boolean"],
    [{ type: "string", enum: ["a"] }, "choice"],
    [{ type: "object", properties: {} }, "object"],
    [{ type: "object" }, null],
    [{ type: "array", items: { type: "string" } }, "tags"],
    [{ type: "array" }, "tags"],
    [{ type: "array", items: { enum: ["a"] } }, "multi-choice"],
    [
      { type: "array", items: { enum: ["a"] }, "ui:widget": "checkboxes" },
      "checkboxes",
    ],
    [{ type: "array", items: { type: "object" } }, null],
    [{ type: "null" }, null],
  ] as [JsonSchema, string | null][])("%j is %s", (schema, kind) => {
    expect(kindOf(schema)).toBe(kind);
  });
});

// Shaped like llm_whisperer_v2: a then/else that only rewrites a description.
const WHISPERER: JsonSchema = {
  properties: {
    output_mode: {
      type: "string",
      title: "Output mode",
      enum: ["layout_preserving", "image"],
      default: "layout_preserving",
    },
  },
  allOf: [
    {
      if: {
        properties: { output_mode: { const: "image" } },
        required: ["output_mode"],
      },
      // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
      then: {
        properties: { output_mode: { description: "Image mode: PDF only." } },
      },
      else: {
        properties: { output_mode: { description: "Text output." } },
      },
    },
  ],
};

describe("branches beyond the seam", () => {
  const field = (
    schema: JsonSchema,
    values: Record<string, unknown>,
    name: string,
  ) => resolveSchema(schema, values).fields.find((f) => f.name === name);

  it("lets a then or else rewrite a field's description, keeping the field", () => {
    expect(
      field(WHISPERER, { output_mode: "image" }, "output_mode"),
    ).toMatchObject({
      description: "Image mode: PDF only.",
      label: "Output mode",
      kind: "choice",
    });
    expect(
      field(WHISPERER, { output_mode: "layout_preserving" }, "output_mode")
        ?.description,
    ).toBe("Text output.");
    expect(resolveSchema(WHISPERER, {}).fields).toHaveLength(1);
  });

  it("lets a branch redefine a field: later keys win, required accumulates", () => {
    const schema: JsonSchema = {
      required: ["n"],
      properties: { n: { type: "integer", title: "N", maximum: 5 } },
      allOf: [{ properties: { n: { type: "integer", maximum: 9 } } }],
    };
    expect(field(schema, {}, "n")).toMatchObject({
      label: "N",
      maximum: 9,
      required: true,
    });
  });

  it("requires a property dependency's fields once its key is filled", () => {
    const schema: JsonSchema = {
      properties: {
        user: { type: "string" },
        password: { type: "string", format: "password" },
      },
      dependencies: { user: ["password"] },
    };
    expect(field(schema, {}, "password")?.required).toBe(false);
    expect(field(schema, { user: "u" }, "password")?.required).toBe(true);
  });

  it("shows a plain schema dependency once its key is filled", () => {
    const schema: JsonSchema = {
      properties: { proxy: { type: "string" } },
      dependencies: {
        proxy: { properties: { proxy_port: { type: "integer" } } },
      },
    };
    expect(names(schema, {})).toEqual(["proxy"]);
    expect(names(schema, { proxy: "p" })).toEqual(["proxy", "proxy_port"]);
  });

  it("orders fields by ui:order, with * for the rest", () => {
    const schema: JsonSchema = {
      "ui:order": ["c", "*", "a"],
      properties: {
        a: { type: "string" },
        b: { type: "string" },
        c: { type: "string" },
        d: { type: "string" },
      },
    };
    expect(names(schema, {})).toEqual(["c", "b", "d", "a"]);
    expect(names({ ...schema, "ui:order": ["d", "b"] }, {})).toEqual([
      "d",
      "b",
      "a",
      "c",
    ]);
  });

  it("lets a branch narrow a field's choices, default and limits", () => {
    const schema: JsonSchema = {
      properties: {
        tier: { type: "string", title: "Tier", enum: ["a", "b"] },
        model: { type: "string", title: "Model" },
        size: { type: "number", title: "Size" },
      },
      if: { properties: { tier: { const: "a" } } },
      // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
      then: {
        properties: {
          model: { enum: ["m1", "m2"], default: "m1" },
          size: { maximum: 5 },
        },
      },
    };
    const fields = resolveSchema(schema, { tier: "a" }).fields;
    const model = fields.find((f) => f.name === "model");
    expect(model).toMatchObject({
      kind: "choice",
      label: "Model",
      default: "m1",
    });
    expect(model?.options.map((o) => o.raw)).toEqual(["m1", "m2"]);
    expect(fields.find((f) => f.name === "size")?.maximum).toBe(5);
    expect(
      validate(resolveSchema(schema, { tier: "a" }), { tier: "a", model: "m9" })
        .model,
    ).toBeDefined();
  });

  it("keeps a dependency's enum picker whole while its branch applies", () => {
    const schema: JsonSchema = {
      properties: {
        auth: {
          type: "string",
          title: "Auth",
          enum: ["key", "role"],
          default: "key",
        },
      },
      dependencies: {
        auth: {
          oneOf: [
            {
              properties: {
                auth: { enum: ["key"] },
                secret: { type: "string", title: "Secret" },
              },
            },
            { properties: { auth: { enum: ["role"] } } },
          ],
        },
      },
    };
    const form = resolveSchema(schema, { auth: "key" });
    expect(form.fields.find((f) => f.name === "auth")?.options).toHaveLength(2);
    expect(form.fields.map((f) => f.name)).toEqual(["auth", "secret"]);
  });

  it("gives blank and repeated enum values distinct, non-empty option values", () => {
    const options = resolveSchema(
      { properties: { a: { title: "A", enum: ["", "x", 1, "1"] } } },
      {},
    ).fields[0].options;
    expect(options.every((o) => o.value !== "")).toBe(true);
    expect(new Set(options.map((o) => o.value)).size).toBe(4);
    expect(options.map((o) => o.raw)).toEqual(["", "x", 1, "1"]);
    expect(options[0].label).toBe("None");
  });

  it("keeps an enum's own values, so a numeric enum stays numeric", () => {
    const f = field(
      {
        properties: {
          n: { type: "integer", enum: [1, 2], enumNames: ["One", "Two"] },
        },
      },
      {},
      "n",
    );
    expect(f?.options).toEqual([
      { value: "1", label: "One", raw: 1 },
      { value: "2", label: "Two", raw: 2 },
    ]);
  });

  it("reads constraints and read-only", () => {
    const f = field(
      {
        properties: {
          key: {
            type: "string",
            readOnly: true,
            minLength: 2,
            maxLength: 9,
            pattern: "^k",
            examples: ["k-1"],
          },
        },
      },
      {},
      "key",
    );
    expect(f).toMatchObject({
      readOnly: true,
      minLength: 2,
      maxLength: 9,
      pattern: "^k",
      placeholder: "k-1",
    });
  });
});

describe("submitValues", () => {
  it("keeps stored keys the form does not show, drops hidden branches and variant keys", () => {
    const key = resolveSchema(POSTGRES, {}).variants[0].key;
    expect(
      submitValues(POSTGRES, {
        [key]: 1,
        connectorName: "pg",
        connection_url: "postgres://hidden",
        host: "db",
        password: "pw",
        access_token: "t",
        prompt_registry_id: "r",
      }),
    ).toEqual({
      connectorName: "pg",
      host: "db",
      password: "pw",
      access_token: "t",
      prompt_registry_id: "r",
    });
  });

  it("keeps a nested object's unshown keys and drops its hidden branch's fields", () => {
    const schema: JsonSchema = {
      type: "object",
      properties: {
        settings: {
          type: "object",
          properties: {
            name: { type: "string" },
            mode: { type: "string", enum: ["a", "b"] },
            opaque: { type: "object" },
          },
          if: { properties: { mode: { const: "b" } } },
          // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
          then: { properties: { extra: { type: "string" } } },
        },
      },
    };
    expect(
      submitValues(schema, {
        settings: {
          name: "kept",
          mode: "a",
          extra: "hidden branch",
          opaque: { token: "saved" },
          stored: 1,
        },
      }),
    ).toEqual({
      settings: {
        name: "kept",
        mode: "a",
        opaque: { token: "saved" },
        stored: 1,
      },
    });
  });
});

describe("redeclared fields and cleared defaults", () => {
  it("keeps what a typed redeclaration leaves out, such as a password format", () => {
    const schema: JsonSchema = {
      properties: {
        mode: { type: "string", enum: ["a", "b"], default: "a" },
        secret: { type: "string", title: "Secret", format: "password" },
      },
      if: { properties: { mode: { const: "a" } } },
      // biome-ignore lint/suspicious/noThenProperty: JSON Schema's if/then keyword.
      then: {
        properties: { secret: { type: "string", description: "For a" } },
      },
    };
    const secret = resolveSchema(schema, { mode: "a" }).fields.find(
      (f) => f.name === "secret",
    );
    expect(secret).toMatchObject({
      kind: "secret",
      label: "Secret",
      description: "For a",
    });
  });

  it("sends a cleared optional text field blank, so the backend does not apply its default", () => {
    const schema: JsonSchema = {
      required: ["name"],
      properties: {
        name: { type: "string", default: "x" },
        separator: { type: "string", default: "<<<" },
        note: { type: "string" },
        mode: { type: "string", enum: ["a", "b"], default: "a" },
      },
    };
    const values = { name: "", separator: "", note: "", mode: "" };
    expect(submittable(resolveSchema(schema, values), values)).toEqual({
      separator: "",
    });
  });
});
