import { describe, expect, it } from "vitest";
import { resolveSchema } from "./resolve";
import type { JsonSchema } from "./types";
import { isCron, toZod, validate } from "./validate";

const check = (
  property: JsonSchema,
  value: unknown,
  required = false,
): string | undefined => {
  const schema: JsonSchema = {
    required: required ? ["f"] : [],
    properties: { f: { title: "F", ...property } },
  };
  return validate(resolveSchema(schema, { f: value }), { f: value }).f;
};

describe("validate", () => {
  it("requires a required field whatever its kind, and lets an optional one be blank", () => {
    for (const property of [
      { type: "string" },
      { type: "number" },
      { type: "string", enum: ["a"] },
      { type: "array", items: { type: "string" } },
      { type: "string", format: "email" },
    ] as JsonSchema[]) {
      expect(check(property, undefined, true)).toBe("F is required.");
      expect(check(property, "", true)).toBe("F is required.");
      expect(check(property, undefined)).toBeUndefined();
      expect(check(property, "")).toBeUndefined();
    }
    // An empty list is present; minItems limits it.
    expect(
      check({ type: "array", items: { type: "string" } }, [], true),
    ).toBeUndefined();
    expect(
      check(
        { type: "array", items: { type: "string" }, minItems: 1 },
        [],
        true,
      ),
    ).toBe("F needs at least 1 item.");
    expect(check({ type: "boolean" }, false, true)).toBeUndefined();
  });

  it("checks number bounds, steps and type", () => {
    expect(check({ type: "number", exclusiveMinimum: 0 }, 0)).toBe(
      "F must be greater than 0.",
    );
    expect(check({ type: "number", exclusiveMaximum: 1 }, 1)).toBe(
      "F must be less than 1.",
    );
    expect(check({ type: "number", multipleOf: 0.01 }, 0.3)).toBeUndefined();
    expect(
      check({ type: "number", multipleOf: 0.01 }, -1234567.89),
    ).toBeUndefined();
    expect(check({ type: "number", multipleOf: 0.01 }, 0.305)).toBe(
      "F must be a multiple of 0.01.",
    );
    expect(check({ type: "integer" }, "7")).toBeUndefined();
    expect(check({ type: "integer" }, "7.5")).toBe("F must be a whole number.");
  });

  it("checks text length, pattern and formats", () => {
    expect(check({ type: "string", minLength: 3 }, "ab")).toBe(
      "F must be at least 3 characters.",
    );
    expect(check({ type: "string", maxLength: 2 }, "abc")).toBe(
      "F must be at most 2 characters.",
    );
    expect(check({ type: "string", pattern: "^[a-z]+$" }, "A1")).toBe(
      "F must match the required format.",
    );
    expect(
      check({ type: "string", pattern: "^[a-z]+$" }, "ab"),
    ).toBeUndefined();
    // llm_whisperer_v2's page range.
    const pages: JsonSchema = {
      type: "string",
      pattern:
        "^(\\s*\\d+-\\d+|\\s*\\d+-|\\s*\\d+|^$)(,\\d+-\\d+|,\\d+-|,\\d+)*$",
    };
    expect(check(pages, "1-5,7,10-12,50-")).toBeUndefined();
    expect(check(pages, "1 to 5")).toBe("F must match the required format.");
    // A Python-only pattern is left to the server, as it cannot compile here.
    expect(
      check({ type: "string", pattern: "(?i)claude" }, "x"),
    ).toBeUndefined();
    expect(check({ type: "string", format: "email" }, "nope")).toBe(
      "F must be a valid email address.",
    );
    expect(
      check({ type: "string", format: "email" }, "a@b.co"),
    ).toBeUndefined();
    expect(check({ type: "string", format: "uri" }, "nope")).toBe(
      "F must be a valid URL.",
    );
    expect(
      check({ type: "string", format: "uri" }, "http://localhost:11434"),
    ).toBeUndefined();
    // Sent as typed, so surrounding spaces would reach the server.
    expect(check({ type: "string", format: "uri" }, " https://x.io ")).toBe(
      "F must be a valid URL.",
    );
    expect(check({ type: "string", format: "cron" }, "every day")).toBe(
      "F must be a valid cron schedule.",
    );
    expect(
      check({ type: "string", format: "cron" }, "0 9 * * 1-5"),
    ).toBeUndefined();
  });

  it("checks a choice against its options, listing a few", () => {
    const choice: JsonSchema = {
      type: "string",
      enum: ["a", "b", "c", "d", "e", "f"],
    };
    expect(check(choice, "z")).toBe(
      "F must be one of: a, b, c, d (and 2 others).",
    );
    expect(check(choice, "f")).toBeUndefined();
    expect(check({ type: "integer", enum: [1, 2] }, 2)).toBeUndefined();
    expect(check({ type: "integer", enum: [1, 2] }, "2")).toBe(
      "F must be one of: 1, 2.",
    );
  });

  it("checks lists: size, repeats and allowed items", () => {
    const bins: JsonSchema = {
      type: "array",
      items: { type: "string" },
      minItems: 2,
      maxItems: 3,
      uniqueItems: true,
    };
    expect(check(bins, ["a"])).toBe("F needs at least 2 items.");
    expect(check(bins, ["a", "b", "c", "d"])).toBe("F takes at most 3 items.");
    expect(check(bins, ["a", "a"])).toBe("F must not repeat an item.");
    expect(check(bins, ["a", "b"])).toBeUndefined();
    const types: JsonSchema = {
      type: "array",
      items: { enum: ["PDF", "Images"] },
    };
    expect(check(types, ["PDF", "Video"])).toBe(
      "F must only hold: PDF, Images.",
    );
  });

  it("puts a nested field's message under its dotted path", () => {
    const schema: JsonSchema = {
      properties: {
        safety: {
          type: "object",
          title: "Safety",
          required: ["level"],
          properties: {
            level: { type: "integer", title: "Level", maximum: 3 },
          },
        },
      },
    };
    const form = resolveSchema(schema, {});
    expect(validate(form, {})).toEqual({
      "safety.level": "Level is required.",
    });
    expect(validate(form, { safety: { level: 9 } })).toEqual({
      "safety.level": "Level must be at most 3.",
    });
  });

  it("skips read-only and hidden fields, which the user cannot fix", () => {
    expect(
      check({ type: "string", readOnly: true }, undefined, true),
    ).toBeUndefined();
    expect(
      check({ type: "string", "ui:widget": "hidden" }, undefined, true),
    ).toBeUndefined();
  });

  it("gives the same rules as a zod schema, for a react-hook-form resolver", () => {
    const form = resolveSchema(
      { required: ["a"], properties: { a: { type: "string" } } },
      {},
    );
    const result = toZod(form).safeParse({ a: "", extra: 1 });
    expect(result.success).toBe(false);
    expect(toZod(form).safeParse({ a: "x", token: "kept" })).toEqual({
      success: true,
      data: { a: "x", token: "kept" },
    });
  });

  it("parses a field to the same type whether or not it is required", () => {
    const form = resolveSchema(
      {
        required: ["timeout"],
        properties: {
          timeout: { type: "integer", title: "Timeout" },
          retries: { type: "integer", title: "Retries" },
        },
      },
      {},
    );
    expect(toZod(form).parse({ timeout: "7", retries: "3" })).toEqual({
      timeout: 7,
      retries: 3,
    });
    expect(toZod(form).safeParse({ timeout: "" }).error?.issues).toMatchObject([
      { path: ["timeout"], message: "Timeout is required." },
    ]);
  });
});

describe("isCron", () => {
  it("accepts cron expressions only", () => {
    expect(isCron("*/5 * * * *")).toBe(true);
    expect(isCron("0 0 1 1 *")).toBe(true);
    expect(isCron("soon")).toBe(false);
  });
});

describe("web addresses and unreadable numbers", () => {
  it("takes only a web address with a host for format url, any scheme for uri", () => {
    const url: JsonSchema = { type: "string", format: "url" };
    expect(check(url, "localhost:8000")).toBe("F must be a valid URL.");
    expect(check(url, "foo:bar")).toBe("F must be a valid URL.");
    expect(check(url, "http://localhost:8000")).toBeUndefined();
    expect(check(url, "https://api.example.com/v1")).toBeUndefined();
    expect(check(url, "ftp://files.example.com")).toBeUndefined();
    expect(check(url, "http://10.0.0.1:8000")).toBeUndefined();
    // IPv6 hosts arrive bracketed from `URL.hostname`.
    expect(check(url, "http://[::1]:8000/v1")).toBeUndefined();
    expect(check(url, "https://[2001:db8::1]/")).toBeUndefined();
    expect(check(url, "https://[not-ipv6]/")).toBe("F must be a valid URL.");
    // `uri` takes any scheme.
    expect(
      check({ type: "string", format: "uri" }, "localhost:19530"),
    ).toBeUndefined();
  });

  it("rejects a number the browser could not read", () => {
    expect(check({ type: "number" }, Number.NaN)).toBe("F must be a number.");
    expect(check({ type: "number" }, Number.NaN, true)).toBe(
      "F must be a number.",
    );
  });
});
