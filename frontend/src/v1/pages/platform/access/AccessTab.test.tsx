import { screen } from "@testing-library/react";
import { DEFAULT_SESSION, mockApi, renderV1 } from "@v1/test";
import { capabilityHandlers } from "@v1/test/fixtures/capabilities";
import { useLocation } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { AccessTab } from "./AccessTab";
import { segmentFromPath, segmentPath } from "./segments";

const ORG = DEFAULT_SESSION.organization.urlName;

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

function open(route: string) {
  mockApi(...capabilityHandlers(DEFAULT_SESSION));
  return renderV1(
    <>
      <AccessTab />
      <Where />
    </>,
    { route, path: "/:orgName/settings/platform/*" },
  );
}

describe("segments", () => {
  it("reads the segment from the path", () => {
    expect(segmentFromPath("/acme/settings/platform/access")).toBe("members");
    expect(segmentFromPath("/acme/settings/platform/access/permissions")).toBe(
      "permissions",
    );
    expect(segmentFromPath("/acme/settings/platform/access/groups/7")).toBe(
      "groups",
    );
    expect(segmentFromPath("/acme/settings/platform/access/nope")).toBe(
      "members",
    );
  });

  it("builds each segment's URL, encoding the organisation", () => {
    expect(segmentPath("a b", "members")).toBe(
      "/a%20b/settings/platform/access",
    );
    expect(segmentPath("acme", "permissions")).toBe(
      "/acme/settings/platform/access/permissions",
    );
  });
});

describe("AccessTab", () => {
  it("shows Permissions at its sub-route, with the segment switch", async () => {
    const { container } = open(`/${ORG}/settings/platform/access/permissions`);
    expect(
      await screen.findByTestId("platform-permissions-headline"),
    ).toBeVisible();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "Members",
      "Groups",
      "Permissions",
    ]);
    expect(screen.getByRole("tab", { name: "Permissions" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await expect(container).toHaveNoA11yViolations();
  });

  it("switches segment by URL", async () => {
    const { user } = open(`/${ORG}/settings/platform/access`);
    expect(screen.getByTestId("platform-access-pending")).toHaveTextContent(
      "Members is not built yet.",
    );
    await user.click(screen.getByRole("tab", { name: "Permissions" }));
    expect(screen.getByTestId("where")).toHaveTextContent(
      `/${ORG}/settings/platform/access/permissions`,
    );
    expect(
      await screen.findByTestId("platform-permissions-headline"),
    ).toBeVisible();
    await user.click(screen.getByRole("tab", { name: "Groups" }));
    expect(screen.getByTestId("where")).toHaveTextContent(
      `/${ORG}/settings/platform/access/groups`,
    );
    expect(screen.getByTestId("platform-access-pending")).toHaveTextContent(
      "Groups is not built yet.",
    );
  });
});
