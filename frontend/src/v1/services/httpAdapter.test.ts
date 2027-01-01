import { HttpResponse, http as mock, mockApi } from "@v1/test";
import { afterEach, describe, expect, it } from "vitest";
import { ApiError, REQUEST_ID_HEADER } from "./errors";
import { http } from "./http";
import { wrapHttpAdapter } from "./httpAdapter";

const URL = "/api/v1/echo/";

type Echo = { requestId: string | null };

function mockEcho(): void {
  mockApi(
    mock.get(URL, ({ request }) =>
      HttpResponse.json<Echo>({
        requestId: request.headers.get(REQUEST_ID_HEADER),
      }),
    ),
  );
}

describe("wrapHttpAdapter", () => {
  afterEach(() => wrapHttpAdapter(null));

  it("runs the step before the request, which keeps its headers", async () => {
    mockEcho();
    const steps: string[] = [];
    wrapHttpAdapter((next) => (config) => {
      steps.push(config.url ?? "");
      return next(config);
    });

    const { data } = await http.get<Echo>(URL);

    expect(steps).toEqual([URL]);
    expect(data.requestId).toBeTruthy();
  });

  it("maps an error the step raises like any other", async () => {
    mockEcho();
    wrapHttpAdapter(() => () => Promise.reject(new Error("refused")));

    await expect(http.get(URL)).rejects.toBeInstanceOf(ApiError);
  });
});
