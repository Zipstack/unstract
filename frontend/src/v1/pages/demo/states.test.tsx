import { screen, within } from "@testing-library/react";
import { SCREEN_STATES_GALLERY } from "@v1/components/patterns/screen-states/screen-states.gallery";
import { renderV1 } from "@v1/test";
import { expect, it } from "vitest";
import { DemoStatesPage } from "./states";

const render = () =>
  renderV1(<DemoStatesPage />, {
    route: "/acme/v1-demo-states",
    path: "/:orgName/v1-demo-states",
  });

it("shows every gallery entry under its own heading", () => {
  render();
  for (const { name } of SCREEN_STATES_GALLERY) {
    const section = screen.getByRole("region", { name });
    expect(
      within(section).getByRole("heading", { level: 2, name }),
    ).toBeInTheDocument();
  }
});

it("switches the page's theme", async () => {
  const { user } = render();
  for (const theme of ["dark", "unstract", "light"]) {
    await user.click(screen.getByRole("button", { name: theme }));
    expect(
      screen
        .getByTestId("v1-demo-states")
        .closest(".v1")
        ?.getAttribute("data-theme"),
    ).toBe(theme);
  }
});
