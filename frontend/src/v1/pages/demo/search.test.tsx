import { screen } from "@testing-library/react";
import type { SearchResponse } from "@v1/services/globalSearch";
import {
  apiPath,
  DEFAULT_SESSION,
  HttpResponse,
  http,
  mockApi,
  renderV1,
} from "@v1/test";
import { expect, it } from "vitest";
import { DemoSearchPage, demoResolveUrl } from "./search";

const ORG_NAME = DEFAULT_SESSION.organization.urlName;
const at = {
  route: `/${ORG_NAME}/v1-demo-search`,
  path: "/:orgName/v1-demo-search",
};

const RESPONSE: SearchResponse = {
  query: "inv",
  groups: [
    {
      type: "workflow",
      label: "Workflows",
      has_more: false,
      results: [
        {
          type: "workflow",
          id: "w1",
          name: "Invoice to ERP sync",
          context: null,
          match: "name_prefix",
          route: { key: "workflow.detail", params: { id: "w1" } },
        },
      ],
    },
    {
      type: "connector",
      label: "Connectors",
      has_more: false,
      results: [
        {
          type: "connector",
          id: "c1",
          name: "Invoices SFTP drop",
          context: "sftp",
          match: "name_prefix",
          route: { key: "connector.detail", params: { id: "c1" } },
        },
      ],
    },
  ],
  failed_types: [],
};

it("opens workflows and Prompt Studio projects back on the page, and nothing else", () => {
  const params = { orgName: "acme corp", id: "w 1" };
  expect(demoResolveUrl("UN05", "/:orgName/workflows/:id", params)).toBe(
    "/acme%20corp/v1-demo-search?opened=UN05%3Aw+1",
  );
  expect(demoResolveUrl("UN03", "/:orgName/tools/:id", params)).not.toBeNull();
  expect(
    demoResolveUrl("UN16", "/:orgName/settings/connectors/:id", params),
  ).toBeNull();
  expect(
    demoResolveUrl("UN05", "/:orgName/workflows", { orgName: "acme" }),
  ).toBeNull();
});

it("searches the API, greys out what it cannot open, and opens the rest", async () => {
  mockApi(
    http.get(`*${apiPath(DEFAULT_SESSION, "/search/")}`, () =>
      HttpResponse.json(RESPONSE),
    ),
  );
  const { user } = renderV1(<DemoSearchPage />, at);
  expect(screen.getByTestId("v1-demo-search-opened")).toHaveTextContent(
    "Nothing opened yet",
  );
  await user.click(screen.getByRole("button", { name: "Search" }));
  await user.type(screen.getByRole("combobox", { name: "Search" }), "inv");
  const connector = await screen.findByRole("option", {
    name: /Invoices SFTP drop/,
  });
  expect(connector).toHaveAttribute("aria-disabled", "true");
  await user.click(screen.getByRole("option", { name: /Invoice to ERP sync/ }));
  expect(screen.getByTestId("v1-demo-search-opened")).toHaveTextContent(
    "Opened UN05:w1",
  );
});
