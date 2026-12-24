import { describe, expect, it } from "vitest";
import {
  groupProviders,
  isNoOpProvider,
  normaliseProviderName,
  popularKeys,
} from "./providers";
import type { Provider } from "./types";

const provider = (id: string, name: string): Provider => ({
  id,
  name,
  description: "",
  icon: "",
});

describe("normaliseProviderName", () => {
  it("uses the curated name for code names", () => {
    expect(
      normaliseProviderName("azureopenai|9770f3f6", "AzureOpenAIEmbedding"),
    ).toBe("Azure OpenAI");
    expect(normaliseProviderName("bedrock|8d18571f", "AWSBedrock")).toBe(
      "AWS Bedrock",
    );
    expect(normaliseProviderName("minio|c799f6e3", "S3/Minio")).toBe(
      "S3 / MinIO",
    );
  });

  it("tidies other names", () => {
    expect(normaliseProviderName("acme|1", "Acme  connector")).toBe("Acme");
    expect(normaliseProviderName("acme|1", "AcmeEmbedding")).toBe("Acme");
    expect(normaliseProviderName("acme|1", "Acme Embedding")).toBe("Acme");
    expect(normaliseProviderName("anthropic|1", "Anthropic")).toBe("Anthropic");
  });

  it("does not resolve object prototype keys", () => {
    expect(normaliseProviderName("constructor|1", "Constructor")).toBe(
      "Constructor",
    );
  });
});

describe("isNoOpProvider", () => {
  it("recognises No Op adapters by key or name", () => {
    expect(isNoOpProvider("noOpVectorDb|ca4d6056", "No Op VectorDB")).toBe(
      true,
    );
    expect(isNoOpProvider("noOpX2text|mp66d1op", "Anything")).toBe(true);
    expect(isNoOpProvider("x|1", "No Op X2Text")).toBe(true);
    expect(isNoOpProvider("openai|1", "OpenAI")).toBe(false);
    expect(isNoOpProvider("noodle|1", "Noodle")).toBe(false);
  });
});

describe("groupProviders", () => {
  const LLM = { kind: "adapter", adapterType: "LLM" } as const;
  const list = [
    provider("ollama|1", "Ollama"),
    provider("openai|1", "OpenAI"),
    provider("anthropic|1", "Anthropic"),
  ];

  it("lists Popular in curated order and All A–Z", () => {
    const groups = groupProviders(list, LLM, "");
    expect(groups.popular.map((p) => p.name)).toEqual(["OpenAI", "Anthropic"]);
    expect(groups.all.map((p) => p.name)).toEqual([
      "Anthropic",
      "Ollama",
      "OpenAI",
    ]);
  });

  it("shows only matches when searching, by name or key", () => {
    expect(groupProviders(list, LLM, "  olla ")).toEqual({
      popular: [],
      all: [list[0]],
    });
    expect(groupProviders(list, LLM, "zzz").all).toEqual([]);
  });

  it("has a Popular list per target", () => {
    expect(popularKeys({ kind: "connector" })).toContain("gdrive");
    expect(popularKeys({ kind: "adapter", adapterType: "OCR" })).toEqual([]);
  });
});
