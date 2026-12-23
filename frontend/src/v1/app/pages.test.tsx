import { screen } from "@testing-library/react";
import { renderV1 } from "@v1/test";
import { Suspense } from "react";
import { expect, it } from "vitest";
import { PAGE_COMPONENTS } from "./pages";

it.each([
  ["AH02", "Home"],
  ["AH07", "My Subscriptions"],
] as const)(
  "%s renders API Hub's %s page",
  async (key, name) => {
    const Page = PAGE_COMPONENTS[key];
    renderV1(<Suspense fallback={null}>{Page && <Page />}</Suspense>);
    // The first lazy load can take seconds on a busy run.
    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name },
        { timeout: 10_000 },
      ),
    ).toBeInTheDocument();
  },
  15_000,
);
