import { screen } from "@testing-library/react";
import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  mockApi,
  renderV1,
} from "@v1/test";
import { adapterFixtures, adapterHandlers } from "@v1/test/fixtures/adapters";
import { expect, it } from "vitest";
import { DemoPage } from "./index";

const ORG = DEFAULT_SESSION.organization.id;
const at = {
  route: `/${DEFAULT_SESSION.organization.urlName}/v1-demo`,
  path: "/:orgName/v1-demo",
};

it("lists the organisation's LLM adapters through the sample service", async () => {
  const seen: URL[] = [];
  mockApi(...adapterHandlers(DEFAULT_SESSION, adapterFixtures.llm, seen));
  const { container } = renderV1(<DemoPage />, at);
  expect(await screen.findByText("OpenAI GPT-4o")).toBeInTheDocument();
  expect(screen.getByText("Claude")).toBeInTheDocument();
  expect(seen[0]?.pathname).toBe(`/api/v1/unstract/${ORG}/adapter/`);
  expect(seen[0]?.searchParams.get("adapter_type")).toBe("LLM");
  await expect(container).toHaveNoA11yViolations();
});

it("says so when there are none", async () => {
  mockApi(...adapterHandlers(DEFAULT_SESSION, []));
  renderV1(<DemoPage />, at);
  expect(await screen.findByText("No LLM adapters yet.")).toBeInTheDocument();
});

it("mounts the profile flows on every settings list at /v1-demo/profiles", async () => {
  const path = (p: `/${string}`) => apiPath(DEFAULT_SESSION, p);
  mockApi(
    http.get(path("/organization/capabilities/"), () =>
      HttpResponse.json({ capabilities: [] }),
    ),
    http.get(path("/adapter/"), () => HttpResponse.json([])),
    http.get(path("/connector/"), () => HttpResponse.json([])),
    http.get(path("/supported_adapters/"), () => HttpResponse.json([])),
    http.get(path("/supported_connectors/"), () => HttpResponse.json([])),
  );
  renderV1(<DemoPage />, {
    route: `/${DEFAULT_SESSION.organization.urlName}/v1-demo/profiles`,
    path: "/:orgName/v1-demo/profiles",
  });
  expect(await screen.findByTestId("v1-demo-profiles")).toBeInTheDocument();
  expect(
    screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent),
  ).toEqual([
    "LLMs",
    "Embedding",
    "Vector DBs",
    "Text extractors",
    "OCR",
    "Connectors",
  ]);
  expect(await screen.findAllByText("No profiles yet.")).toHaveLength(5);
  expect(screen.getByText("No connectors yet.")).toBeInTheDocument();
});
