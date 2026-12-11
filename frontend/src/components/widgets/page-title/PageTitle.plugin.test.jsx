import { render, waitFor } from "@testing-library/react";
import { HelmetProvider } from "react-helmet-async";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

// Cloud builds ship this store; OSS does not (see PageTitle.test.jsx).
const store = vi.hoisted(() => ({ selectedProduct: null }));
vi.mock("../../../plugins/store/select-product-store.js", () => ({
  useSelectedProductStore: (select) => select(store),
}));

const { PageTitle } = await import("./PageTitle.jsx");

function renderTitle(path = "/org/dashboard") {
  render(
    <HelmetProvider>
      <MemoryRouter initialEntries={[path]}>
        <PageTitle />
      </MemoryRouter>
    </HelmetProvider>,
  );
}

describe("PageTitle with the product store", () => {
  beforeEach(() => {
    store.selectedProduct = null;
  });

  it("names Document Studio when it is the chosen product", async () => {
    store.selectedProduct = "unstract";
    renderTitle();
    await waitFor(() =>
      expect(document.title).toBe("Unstract Document Studio"),
    );
  });

  it("keeps other products on the brand alone", async () => {
    store.selectedProduct = "llm-whisperer";
    renderTitle();
    await waitFor(() => expect(document.title).toBe("Unstract"));
  });

  it("keeps the brand alone until a product is chosen", async () => {
    renderTitle("/landing");
    await waitFor(() => expect(document.title).toBe("Unstract"));
  });

  it("lets the chosen product win over the path", async () => {
    store.selectedProduct = "unstract";
    renderTitle("/verticals/bank-statement");
    await waitFor(() =>
      expect(document.title).toBe("Unstract Document Studio"),
    );
  });
});
