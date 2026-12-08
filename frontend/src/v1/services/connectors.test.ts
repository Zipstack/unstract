import {
  apiPath,
  createTestQueryClient,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  mockApi,
} from "@v1/test";
import {
  connectorProviders,
  connectorRows,
  gdriveDetail,
  minioSchema,
} from "@v1/test/fixtures/profiles";
import { describe, expect, it } from "vitest";
import { connectorKeys, connectorQueries, deleteConnector } from "./connectors";
import { setOrganizationId } from "./context";
import { getOAuthCacheKey } from "./oauth";

const path = (p: `/${string}`) => apiPath(DEFAULT_SESSION, p);

describe("connector queries", () => {
  it("fetch for the organisation in their key", async () => {
    setOrganizationId(DEFAULT_SESSION.organization.id);
    const seen: string[] = [];
    mockApi(
      http.get(path("/connector/"), ({ request }) => {
        seen.push(new URL(request.url).search);
        return HttpResponse.json(connectorRows);
      }),
      http.get(path("/connector/c1/"), () => HttpResponse.json(gdriveDetail)),
      http.get(path("/supported_connectors/"), ({ request }) => {
        seen.push(new URL(request.url).search);
        return HttpResponse.json(connectorProviders);
      }),
      http.get(path("/connector_schema/"), () =>
        HttpResponse.json(minioSchema),
      ),
    );
    const client = createTestQueryClient();
    expect(
      await client.fetchQuery(
        connectorQueries.list({ connectorMode: "DATABASE" }),
      ),
    ).toEqual(connectorRows);
    expect(await client.fetchQuery(connectorQueries.detail("c1"))).toEqual(
      gdriveDetail,
    );
    expect(
      await client.fetchQuery(connectorQueries.providers("FILESYSTEM")),
    ).toEqual(connectorProviders);
    expect(await client.fetchQuery(connectorQueries.schema("minio|1"))).toEqual(
      minioSchema,
    );
    expect(seen).toEqual([
      "?connector_mode=DATABASE",
      "?connector_mode=FILESYSTEM",
    ]);
    expect(connectorKeys.providers()).toEqual([
      DEFAULT_SESSION.organization.id,
      "connectors",
      "providers",
      "all",
    ]);
  });

  it("deletes by id", async () => {
    setOrganizationId(DEFAULT_SESSION.organization.id);
    let deleted = false;
    mockApi(
      http.delete(path("/connector/c%2F1/"), () => {
        deleted = true;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    await deleteConnector("c/1");
    expect(deleted).toBe(true);
  });
});

describe("getOAuthCacheKey", () => {
  it("rejects a reply without a key", async () => {
    mockApi(
      http.get("/api/v1/oauth/cache-key/google-oauth2", () =>
        HttpResponse.json({}),
      ),
    );
    await expect(getOAuthCacheKey("google-oauth2")).rejects.toThrow(
      "OAuth cache-key reply carried no key",
    );
  });
});
