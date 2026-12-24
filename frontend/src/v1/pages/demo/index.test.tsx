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
import { useLocation } from "react-router-dom";
import { expect, it } from "vitest";
import { DemoPage, DemoReviewPage } from "./index";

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
  expect(
    screen.getByRole("heading", { level: 1, name: "v1 demo page" }),
  ).toBeInTheDocument();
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

it.each([
  "/v1-demo/profiles",
  "/v1-demo/profiles/",
])("mounts the profile flows on every settings list at %s", async (suffix) => {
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
    route: `/${DEFAULT_SESSION.organization.urlName}${suffix}`,
    path: "/:orgName/v1-demo/profiles",
  });
  expect(await screen.findByTestId("v1-demo-profiles")).toBeInTheDocument();
  expect(
    screen.getByRole("heading", { level: 1, name: "Profile flows" }),
  ).toBeInTheDocument();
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

const URL_NAME = DEFAULT_SESSION.organization.urlName;

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

it.each([
  ["Queue", `/${URL_NAME}/v1-demo-review`, "Review queue"],
  ["Details", `/${URL_NAME}/v1-demo-review/details`, "Review details"],
  ["Details", `/${URL_NAME}/v1-demo-review/details/`, "Review details"],
  ["Queue", `/${URL_NAME}/v1-demo-review/`, "Review queue"],
])("the review page selects %s from the route", (tab, route, content) => {
  renderV1(<DemoReviewPage />, {
    route,
    path: "/:orgName/v1-demo-review/*",
  });
  expect(screen.getByRole("tab", { name: tab })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByText(content)).toBeInTheDocument();
});

it("the review page has a back link to the demo page and tabs that change the route", async () => {
  const { container, user } = renderV1(
    <>
      <DemoReviewPage />
      <Where />
    </>,
    {
      route: `/${URL_NAME}/v1-demo-review`,
      path: "/:orgName/v1-demo-review/*",
    },
  );
  expect(
    screen.getByRole("heading", { level: 1, name: "v1 demo review" }),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "Back to v1 demo page" }),
  ).toHaveAttribute("href", `/${URL_NAME}/v1-demo`);
  await user.click(screen.getByRole("tab", { name: "Details" }));
  expect(screen.getByTestId("where")).toHaveTextContent(
    `/${URL_NAME}/v1-demo-review/details`,
  );
  expect(screen.getByText("Review details")).toBeInTheDocument();
  await user.click(screen.getByRole("tab", { name: "Queue" }));
  expect(screen.getByTestId("where")).toHaveTextContent(
    `/${URL_NAME}/v1-demo-review`,
  );
  await expect(container).toHaveNoA11yViolations();
});
