import { render, waitFor } from "@testing-library/react";
import { HelmetProvider } from "react-helmet-async";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { PageTitle } from "./PageTitle.jsx";

function renderTitle(props, path = "/org/dashboard") {
  render(
    <HelmetProvider>
      <MemoryRouter initialEntries={[path]}>
        <PageTitle {...props} />
      </MemoryRouter>
    </HelmetProvider>,
  );
}

describe("PageTitle", () => {
  it("names the product when a page has no title of its own", async () => {
    renderTitle({});
    await waitFor(() =>
      expect(document.title).toBe("Unstract Document Studio"),
    );
  });

  it("ends a page's own title in the brand", async () => {
    renderTitle({ title: "Invoice parser" });
    await waitFor(() =>
      expect(document.title).toBe("Invoice parser - Unstract"),
    );
  });

  it("keeps API Hub pages on the brand alone", async () => {
    renderTitle({}, "/verticals/bank-statement");
    await waitFor(() => expect(document.title).toBe("Unstract"));
  });
});
