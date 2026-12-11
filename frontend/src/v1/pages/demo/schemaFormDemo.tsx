/* [TEMP] UN-4416 dev preview only: SchemaForm against the real dev API. Do not merge. */

import {
  type JsonSchema,
  resolveSchema,
  SchemaForm,
  submitValues,
  validate,
  withDefaults,
} from "@v1/components/patterns/schema-form";
import { http, orgPath } from "@v1/services/http";
import { useThemeStore } from "@v1/stores/theme";
import { type JSX, useEffect, useState } from "react";

type Kind =
  | "LLM"
  | "EMBEDDING"
  | "VECTOR_DB"
  | "X2TEXT"
  | "OCR"
  | "CONNECTOR"
  | "TOOL";
const KINDS: readonly Kind[] = [
  "LLM",
  "EMBEDDING",
  "VECTOR_DB",
  "X2TEXT",
  "OCR",
  "CONNECTOR",
  "TOOL",
];

type Provider = { id: string; name: string; oauth?: boolean };

async function listProviders(kind: Kind): Promise<Provider[]> {
  if (kind === "CONNECTOR") {
    const { data } = await http.get<Record<string, unknown>[]>(
      orgPath("/supported_connectors/"),
    );
    return data.map((d) => ({
      id: String(d.id),
      name: String(d.name),
      oauth: Boolean(d.oauth),
    }));
  }
  if (kind === "TOOL") {
    const { data } = await http.get<Record<string, unknown>[]>(
      orgPath("/tool/"),
    );
    return data.map((d) => ({
      id: String(d.function_name),
      name: String(d.name ?? d.function_name),
    }));
  }
  const { data } = await http.get<Record<string, unknown>[]>(
    orgPath("/supported_adapters/"),
    {
      params: { adapter_type: kind },
    },
  );
  return data.map((d) => ({ id: String(d.id), name: String(d.name) }));
}

async function loadSchema(
  kind: Kind,
  id: string,
): Promise<{ schema: JsonSchema; oauth: string }> {
  if (kind === "TOOL") {
    const { data } = await http.get<JsonSchema>(
      orgPath("/tool_settings_schema/"),
      {
        params: { function_name: id },
      },
    );
    return { schema: data, oauth: "" };
  }
  const path = kind === "CONNECTOR" ? "/connector_schema/" : "/adapter_schema/";
  const { data } = await http.get<{
    json_schema: JsonSchema;
    oauth?: boolean;
    python_social_auth_backend?: string;
  }>(orgPath(path), { params: { id } });
  return {
    schema: data.json_schema ?? {},
    oauth: data.oauth ? (data.python_social_auth_backend ?? "") : "",
  };
}

export function SchemaFormDemo(): JSX.Element {
  const theme = useThemeStore((s) => s.mode);
  const setTheme = useThemeStore((s) => s.setPreference);
  const [kind, setKind] = useState<Kind>("LLM");
  const [providers, setProviders] = useState<Provider[]>([]);
  const [providerId, setProviderId] = useState("");
  const [schema, setSchema] = useState<JsonSchema | null>(null);
  const [oauth, setOauth] = useState("");
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [payload, setPayload] = useState<unknown>(null);
  const [status, setStatus] = useState("");
  const [popup, setPopup] = useState(false);
  const [createdId, setCreatedId] = useState<string | null>(null);

  useEffect(() => {
    setProviders([]);
    setProviderId("");
    setSchema(null);
    listProviders(kind)
      .then(setProviders)
      .catch((e: unknown) => setStatus(`providers failed: ${String(e)}`));
  }, [kind]);

  useEffect(() => {
    if (!providerId) return;
    setSchema(null);
    setPayload(null);
    setErrors({});
    loadSchema(kind, providerId)
      .then(({ schema: s, oauth: o }) => {
        setSchema(s);
        setOauth(o);
        setValues(withDefaults(s, {}));
      })
      .catch((e: unknown) => setStatus(`schema failed: ${String(e)}`));
  }, [kind, providerId]);

  const onSubmit = () => {
    if (!schema) return;
    const found = validate(resolveSchema(schema, values), values);
    setErrors(found);
    setPayload(
      Object.keys(found).length === 0
        ? submitValues(schema, values)
        : { errors: found },
    );
  };

  const createAdapter = async () => {
    if (!schema || kind === "CONNECTOR" || kind === "TOOL") return;
    const found = validate(resolveSchema(schema, values), values);
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    const metadata = { ...submitValues(schema, values) } as Record<
      string,
      unknown
    >;
    const name = `v1-test-${Date.now()}`;
    delete metadata.adapter_name;
    try {
      const { data } = await http.post<{ id: string }>(orgPath("/adapter/"), {
        adapter_id: providerId,
        adapter_metadata: metadata,
        adapter_type: kind,
        adapter_name: name,
      });
      setCreatedId(data.id);
      setStatus(`created ${name} (${data.id})`);
    } catch (e: unknown) {
      setStatus(
        `create failed: ${JSON.stringify((e as { response?: { data?: unknown } }).response?.data ?? String(e))}`,
      );
    }
  };

  const deleteAdapter = async () => {
    if (!createdId) return;
    try {
      await http.delete(orgPath(`/adapter/${createdId}/`));
      setStatus(`deleted ${createdId}`);
      setCreatedId(null);
    } catch (e: unknown) {
      setStatus(`delete failed: ${String(e)}`);
    }
  };

  // v0's OAuthDs flow: a cache key, then the provider's login in a popup.
  const signIn = async () => {
    try {
      const { data } = await http.get<{ cache_key: string }>(
        `/api/v1/oauth/cache-key/${oauth}`,
      );
      const url = `${window.location.origin}/api/v1/oauth/login/${oauth}?oauth-key=${encodeURIComponent(data.cache_key)}`;
      const w = window.open(url, "_blank", "width=500,height=600");
      setPopup(w !== null);
    } catch (e: unknown) {
      setStatus(`oauth failed: ${String(e)}`);
    }
  };

  return (
    <main className="ui:flex ui:flex-col ui:gap-4 ui:p-6" data-testid="v1-demo">
      <h1 className="ui:text-page-title">v1 schema form demo (TEMP)</h1>
      <div className="ui:flex ui:gap-4 ui:flex-wrap">
        <label>
          Theme{" "}
          <select
            data-testid="demo-theme"
            value={theme}
            onChange={(e) => setTheme(e.target.value as "light")}
          >
            <option value="light">light</option>
            <option value="dark">dark</option>
            <option value="unstract">unstract</option>
          </select>
        </label>
        <label>
          Kind{" "}
          <select
            data-testid="demo-kind"
            value={kind}
            onChange={(e) => setKind(e.target.value as Kind)}
          >
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <label>
          Provider{" "}
          <select
            data-testid="demo-provider"
            value={providerId}
            onChange={(e) => setProviderId(e.target.value)}
          >
            <option value="">-- pick ({providers.length}) --</option>
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p data-testid="demo-status">{status}</p>
      {schema && (
        <section className="ui:flex ui:flex-col ui:gap-3 ui:max-w-xl">
          <SchemaForm
            schema={schema}
            values={values}
            onChange={(next) => setValues(withDefaults(schema, next))}
            errors={errors}
            showDescription
            oauth={
              oauth
                ? {
                    provider: oauth,
                    onSignIn: () => void signIn(),
                    signedIn: false,
                  }
                : undefined
            }
          />
          <div className="ui:flex ui:gap-2">
            <button type="button" data-testid="demo-submit" onClick={onSubmit}>
              Submit
            </button>
            {kind !== "CONNECTOR" && kind !== "TOOL" && (
              <>
                <button
                  type="button"
                  data-testid="demo-create"
                  onClick={createAdapter}
                >
                  Create v1-test adapter
                </button>
                <button
                  type="button"
                  data-testid="demo-delete"
                  onClick={deleteAdapter}
                  disabled={!createdId}
                >
                  Delete it
                </button>
              </>
            )}
          </div>
          <p data-testid="demo-popup">
            {popup ? `popup opened (${oauth})` : ""}
          </p>
          <pre data-testid="demo-payload" className="ui:whitespace-pre-wrap">
            {payload === null ? "" : JSON.stringify(payload, null, 2)}
          </pre>
        </section>
      )}
    </main>
  );
}
